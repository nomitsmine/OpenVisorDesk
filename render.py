"""Direct3D 11 renderer and screen capture, called directly through ctypes.

Everything here is a Windows system component: d3d11, dxgi and d3dcompiler_47.
Captured frames stay in graphics memory and are never saved, except by
Renderer.save_png, which only the test options use.
"""
import ctypes as C
import math
import struct
import zlib
from ctypes import wintypes as W

from displays import split_rows
from tracking import GUID, k32, q_conj, q_rotate

user32 = C.WinDLL("user32", use_last_error=True)
d3d11 = C.WinDLL("d3d11")
dxgi = C.WinDLL("dxgi")
compiler = C.WinDLL("d3dcompiler_47")

WAIT_TIMEOUT, ACCESS_LOST = 0x887A0027, 0x887A0026
BGRA = 87

IID_FACTORY2 = GUID.parse("50c83a1c-e072-4c48-87b0-3630fa36a6d0")
IID_OUTPUT1 = GUID.parse("00cddea8-939b-4b83-a340-a685226666cc")
IID_TEXTURE = GUID.parse("6f15aaf2-d208-4e89-9ab4-489535d34f9c")
IID_SWAPCHAIN2 = GUID.parse("a8be2ac4-199f-4946-b331-79599fb98de7")

SHADER = b"""
cbuffer Params : register(b0) {
    row_major float4x4 mvp;
    float4 rect;     // left, top, right, bottom within the panel, 0..1
    float4 size;     // panel width, panel height, 1 = screen or 2 = screen turned 90 degrees, bend
};
Texture2D image : register(t0);
SamplerState smooth_sampler : register(s0);
struct V { float4 pos : SV_Position; float2 uv : TEXCOORD0; };

V vs(uint id : SV_VertexID) {
    float2 c = float2((id >> 1) / 32.0, id & 1);        // a strip of 32 slices, so it can bend
    float2 p = lerp(rect.xy, rect.zw, c);
    float x = (p.x - 0.5) * size.x, z = 0;
    if (size.w > 0.001) {
        z = (1 - cos(x * size.w)) / size.w;
        x = sin(x * size.w) / size.w;
    }
    V o;
    o.pos = mul(mvp, float4(x, (0.5 - p.y) * size.y, z, 1));
    o.uv = size.z > 1.5 ? float2(c.y, 1 - c.x) : c;
    return o;
}
float4 ps(V i) : SV_Target {
    float4 c = image.Sample(smooth_sampler, i.uv);
    if (size.z > 0.5) {
        float2 e = min(i.uv, 1 - i.uv) / max(fwidth(i.uv), 1e-6);
        c.a = saturate(min(e.x, e.y) + 0.5);
    }
    return c;
}
"""


class RenderError(OSError):
    def __init__(self, what, code):
        self.code = code & 0xFFFFFFFF
        super().__init__(f"{what} failed (0x{self.code:08X})")


_protos = {}


class Com:
    """A COM pointer; methods are called by their position in the interface."""

    def __init__(self, ptr):
        self.ptr = ptr if isinstance(ptr, int) else ptr.value

    def call(self, index, types, *args, result=C.c_long):
        key = (types, result)
        proto = _protos.get(key)
        if proto is None:
            proto = _protos[key] = C.WINFUNCTYPE(result, C.c_void_p, *types)
        table = C.cast(self.ptr, C.POINTER(C.c_void_p))[0]
        return proto(C.cast(table, C.POINTER(C.c_void_p))[index])(self.ptr, *args)

    def make(self, what, index, types, *args):
        """Call a method whose last argument receives a new object."""
        out = C.c_void_p()
        code = self.call(index, types + (P,), *args, C.byref(out))
        if code < 0:
            raise RenderError(what, code)
        return Com(out)

    def query(self, iid):
        return self.make("QueryInterface", 0, (P,), C.byref(iid))

    def release(self):
        if self.ptr:
            self.call(2, (), result=C.c_ulong)
            self.ptr = None


P, U, I, F = C.c_void_p, C.c_uint, C.c_int, C.c_float


class OUTPUT_DESC(C.Structure):
    _fields_ = [("DeviceName", W.WCHAR * 32), ("rect", W.RECT), ("attached", W.BOOL),
                ("rotation", U), ("monitor", W.HANDLE)]


class SWAP_DESC1(C.Structure):
    _fields_ = [("Width", U), ("Height", U), ("Format", U), ("Stereo", W.BOOL), ("Count", U),
                ("Quality", U), ("Usage", U), ("Buffers", U), ("Scaling", U), ("Effect", U),
                ("Alpha", U), ("Flags", U)]


class TEXTURE_DESC(C.Structure):
    _fields_ = [("Width", U), ("Height", U), ("Mips", U), ("Array", U), ("Format", U), ("Count", U),
                ("Quality", U), ("Usage", U), ("Bind", U), ("Cpu", U), ("Misc", U)]


class BUFFER_DESC(C.Structure):
    _fields_ = [("Bytes", U), ("Usage", U), ("Bind", U), ("Cpu", U), ("Misc", U), ("Stride", U)]


class SUBRESOURCE(C.Structure):
    _fields_ = [("data", P), ("pitch", U), ("slice", U)]


class SAMPLER_DESC(C.Structure):
    _fields_ = [("Filter", U), ("U", U), ("V", U), ("W", U), ("Bias", F), ("Aniso", U),
                ("Compare", U), ("Border", F * 4), ("Min", F), ("Max", F)]


class RASTER_DESC(C.Structure):
    _fields_ = [("Fill", U), ("Cull", U), ("Ccw", W.BOOL), ("Bias", I), ("Clamp", F), ("Slope", F),
                ("DepthClip", W.BOOL), ("Scissor", W.BOOL), ("Multisample", W.BOOL), ("Lines", W.BOOL)]


class BLEND_DESC(C.Structure):
    _fields_ = [("AlphaToCoverage", W.BOOL), ("Independent", W.BOOL), ("targets", U * 64)]


class VIEWPORT(C.Structure):
    _fields_ = [("x", F), ("y", F), ("w", F), ("h", F), ("near", F), ("far", F)]


class PARAMS(C.Structure):
    _fields_ = [("mvp", F * 16), ("rect", F * 4), ("size", F * 4)]


class FRAME_INFO(C.Structure):
    _fields_ = [("present_time", C.c_longlong), ("mouse_time", C.c_longlong), ("frames", U),
                ("coalesced", W.BOOL), ("protected", W.BOOL), ("cursor_x", W.LONG),
                ("cursor_y", W.LONG), ("cursor_visible", W.BOOL), ("metadata", U), ("shape_bytes", U)]


class SHAPE_INFO(C.Structure):
    _fields_ = [("type", U), ("width", U), ("height", U), ("pitch", U), ("hot_x", W.LONG), ("hot_y", W.LONG)]


# --------------------------------------------------------------- pure geometry


class Panel:
    """Where one screen hangs around the wearer: angles in radians, size at distance 1."""

    def __init__(self, yaw, pitch, w, h):
        self.yaw, self.pitch, self.w, self.h = yaw, pitch, w, h


def panel_layout(sizes, columns, vfov, gap_deg, curve=0.0):
    """Place the screens. At distance 1 the middle screen is exactly as tall as the view,
    and the others keep their true size next to it."""
    rows = split_rows(len(sizes), columns)
    middle = rows[(len(rows) - 1) // 2]
    unit = 2 * math.tan(math.radians(vfov) / 2) / sizes[middle[len(middle) // 2]][1]
    gap = math.radians(gap_deg)

    def half_width(w):
        if curve < 0.001:
            return math.atan(w / 2)
        a = w * curve / 2
        return math.atan2(math.sin(a) / curve, 1 - (1 - math.cos(a)) / curve)

    panels = [Panel(0.0, 0.0, w * unit, h * unit) for w, h in sizes]
    tall = [2 * math.atan(max(panels[i].h for i in row) / 2) for row in rows]
    top = (sum(tall) + gap * (len(rows) - 1)) / 2
    for row, height in zip(rows, tall):
        wide = [2 * half_width(panels[i].w) for i in row]
        left = (sum(wide) + gap * (len(row) - 1)) / 2
        for i, width in zip(row, wide):
            panels[i].yaw, panels[i].pitch = left - width / 2, top - height / 2
            left -= width + gap
        top -= height + gap
    return panels


def centre_angles(matrix, vfov, aspect):
    """How far right and up of the wearer's gaze a panel's centre is, and its depth."""
    fy = 1 / math.tan(math.radians(vfov) / 2)
    return (math.atan2(matrix[3] * aspect / fy, matrix[15]), math.atan2(matrix[7] / fy, matrix[15]),
            matrix[15])


def panel_matrix(head, yaw, pitch, distance, vfov, aspect):
    """Projection * inverse(head) * panel placement, as 16 row-major floats."""
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    right = (cy, 0.0, -sy)
    up = (sy * sp, cp, cy * sp)
    normal = (sy * cp, -sp, cy * cp)
    # Panels sit on a unit sphere, which slides away from or towards the viewer.
    centre = (-normal[0], -normal[1], -normal[2] - (distance - 1.0))
    inv = q_conj(head)
    r, u, n, c = (q_rotate(inv, v) for v in (right, up, normal, centre))
    fy = 1 / math.tan(math.radians(vfov) / 2)
    fx = fy / aspect
    near, far = 0.05, 50.0
    a, b = far / (near - far), near * far / (near - far)
    return [fx * r[0], fx * u[0], fx * n[0], fx * c[0],
            fy * r[1], fy * u[1], fy * n[1], fy * c[1],
            a * r[2], a * u[2], a * n[2], a * c[2] + b,
            -r[2], -u[2], -n[2], -c[2]]


def cursor_pixels(info, raw):
    """Turn any of the three Windows cursor formats into (w, h, BGRA bytes)."""
    w, h, pitch = info.width, info.height, info.pitch
    if info.type == 2:      # ordinary colour cursor with alpha
        return w, h, b"".join(raw[y * pitch:y * pitch + w * 4] for y in range(h))
    clear, black, white = b"\0\0\0\0", b"\0\0\0\xff", b"\xff\xff\xff\xff"
    pixels, invert = [], set()
    if info.type == 1:      # black/white with a mask, stored one above the other
        h //= 2
        for y in range(h):
            for x in range(w):
                bit = 0x80 >> (x & 7)
                keep = raw[y * pitch + x // 8] & bit
                xor = raw[(y + h) * pitch + x // 8] & bit
                if keep and xor:
                    invert.add((x, y))
                pixels.append((white if xor else clear) if keep else (white if xor else black))
    else:                   # colour with a mask
        for y in range(h):
            for x in range(w):
                b, g, r, a = raw[y * pitch + x * 4:y * pitch + x * 4 + 4]
                if a == 0:
                    pixels.append(bytes((b, g, r, 255)))
                elif b or g or r:
                    invert.add((x, y))
                    pixels.append(white)
                else:
                    pixels.append(clear)
    # "Invert" cursors such as the text beam become white with a black outline.
    for x, y in invert:
        for nx in (x - 1, x, x + 1):
            for ny in (y - 1, y, y + 1):
                if 0 <= nx < w and 0 <= ny < h and pixels[ny * w + nx] == clear:
                    pixels[ny * w + nx] = black
    return w, h, b"".join(pixels)


def png_bytes(w, h, bgra, pitch):
    rows = bytearray()
    for y in range(h):
        row = bgra[y * pitch:y * pitch + w * 4]
        rgb = bytearray(w * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows += b"\0" + rgb

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 3)) + chunk(b"IEND", b""))


# --------------------------------------------------------------------- devices


def find_output(name):
    """Return (adapter, output) for a display such as \\\\.\\DISPLAY1."""
    out = C.c_void_p()
    code = dxgi.CreateDXGIFactory1(C.byref(IID_FACTORY2), C.byref(out))
    if code < 0:
        raise RenderError("CreateDXGIFactory", code)
    factory = Com(out)
    try:
        a = 0
        while True:
            try:
                adapter = factory.make("EnumAdapters", 7, (U,), a)
            except RenderError:
                raise OSError(f"no graphics card is driving {name}") from None
            a += 1
            o = 0
            while True:
                try:
                    output = adapter.make("EnumOutputs", 7, (U,), o)
                except RenderError:
                    break
                o += 1
                desc = OUTPUT_DESC()
                output.call(7, (P,), C.byref(desc))
                if desc.DeviceName == name:
                    return adapter, output
                output.release()
            adapter.release()
    finally:
        factory.release()


class Capture:
    """Live picture of one monitor, kept in a texture with smaller copies (mips)."""

    def __init__(self, renderer, name):
        self.r, self.name = renderer, name
        self.dup = self.tex = self.srv = None
        self.size = (0, 0)
        self.turned = False         # Windows hands over portrait screens lying on their side
        self.cursor = None          # (x, y) in pixels, while visible on this monitor
        self.frames = 0
        self._retry = self.failures = 0
        self._open()

    def _open(self):
        adapter, output = find_output(self.name)
        try:
            desc = OUTPUT_DESC()
            output.call(7, (P,), C.byref(desc))
            self.turned = desc.rotation == 2
            out1 = output.query(IID_OUTPUT1)
            try:
                self.dup = out1.make("DuplicateOutput", 22, (P,), self.r.device.ptr)
            finally:
                out1.release()
        finally:
            output.release()
            adapter.release()

    def _store(self, resource):
        texture = resource.query(IID_TEXTURE)
        try:
            desc = TEXTURE_DESC()
            texture.call(10, (P,), C.byref(desc), result=None)
            if self.size != (desc.Width, desc.Height):
                for old in (self.srv, self.tex):
                    if old:
                        old.release()
                self.tex, self.srv = self.r.texture(desc.Width, desc.Height, desc.Format, mips=True)
                self.size = (desc.Width, desc.Height)
            ctx = self.r.ctx
            ctx.call(46, (P, U, U, U, U, P, U, P), self.tex.ptr, 0, 0, 0, 0, texture.ptr, 0, None, result=None)
            ctx.call(54, (P,), self.srv.ptr, result=None)
            self.frames += 1
        finally:
            texture.release()

    def update(self):
        if self.dup is None:
            self._retry -= 1
            if self._retry <= 0:
                self._retry = 30
                try:
                    self._open()
                    self.failures = 0
                except OSError:
                    self.failures += 1
            return
        info, res = FRAME_INFO(), C.c_void_p()
        code = self.dup.call(8, (U, P, P), 0, C.byref(info), C.byref(res)) & 0xFFFFFFFF
        if code == WAIT_TIMEOUT:
            return
        if code:
            self.dup.release()      # mode change, UAC prompt, lock screen...
            self.dup, self._retry = None, 0
            return
        resource = Com(res)
        try:
            if info.present_time or not self.tex:
                self._store(resource)
            if info.mouse_time:
                self.cursor = (info.cursor_x, info.cursor_y) if info.cursor_visible else None
            if info.shape_bytes:
                buf, need, shape = C.create_string_buffer(info.shape_bytes), U(), SHAPE_INFO()
                if self.dup.call(11, (U, P, P, P), info.shape_bytes, buf, C.byref(need), C.byref(shape)) >= 0:
                    self.r.set_cursor(*cursor_pixels(shape, buf.raw))
        finally:
            resource.release()
            self.dup.call(14, ())

    def close(self):
        for item in (self.dup, self.srv, self.tex):
            if item:
                item.release()
        self.dup = self.srv = self.tex = None


class Renderer:
    def __init__(self, hwnd, width, height, output_name):
        self.width, self.height = width, height
        self.cursor_srv = self.cursor_tex = None
        self.cursor_size = (0, 0)
        adapter, output = find_output(output_name)
        output.release()
        device, ctx = C.c_void_p(), C.c_void_p()
        code = d3d11.D3D11CreateDevice(C.c_void_p(adapter.ptr), 0, None, 0x20, None, 0, 7,
                                       C.byref(device), None, C.byref(ctx))
        if code < 0:
            raise RenderError("D3D11CreateDevice", code)
        self.device, self.ctx = Com(device), Com(ctx)

        factory = adapter.make("GetParent", 6, (P,), C.byref(IID_FACTORY2))
        adapter.release()
        # Flip-model swap chain with a wait handle: one queued frame, lowest delay.
        desc = SWAP_DESC1(width, height, BGRA, 0, 1, 0, 0x20, 2, 0, 4, 0, 0x40)
        self.swap = factory.make("CreateSwapChain", 15, (P, W.HWND, P, P, P),
                                 self.device.ptr, hwnd, C.byref(desc), None, None)
        factory.call(8, (W.HWND, U), hwnd, 3)
        factory.release()
        swap2 = self.swap.query(IID_SWAPCHAIN2)
        swap2.call(31, (U,), 1)
        self.wait_handle = swap2.call(33, (), result=W.HANDLE)
        swap2.release()
        self.back = self.swap.make("GetBuffer", 9, (U, P), 0, C.byref(IID_TEXTURE))
        self.target = self.device.make("CreateRenderTargetView", 9, (P, P), self.back.ptr, None)
        self._pipeline()

    def _compile(self, entry, model):
        code, errors = C.c_void_p(), C.c_void_p()
        hr = compiler.D3DCompile(SHADER, C.c_size_t(len(SHADER)), None, None, None, entry, model,
                                 1 << 15, 0, C.byref(code), C.byref(errors))
        if hr < 0:
            text = C.string_at(Com(errors).call(3, (), result=P)).decode() if errors else ""
            raise OSError("shader error: " + text)
        blob = Com(code)
        return blob, blob.call(3, (), result=P), blob.call(4, (), result=C.c_size_t)

    def _pipeline(self):
        dev, ctx = self.device, self.ctx
        blob, data, size = self._compile(b"vs", b"vs_4_0")
        self.vs = dev.make("CreateVertexShader", 12, (P, C.c_size_t, P), data, size, None)
        blob.release()
        blob, data, size = self._compile(b"ps", b"ps_4_0")
        self.ps = dev.make("CreatePixelShader", 15, (P, C.c_size_t, P), data, size, None)
        blob.release()
        self.cbuf = dev.make("CreateBuffer", 3, (P, P),
                             C.byref(BUFFER_DESC(C.sizeof(PARAMS), 0, 4, 0, 0, 0)), None)
        # Slight negative bias keeps text crisp when panels are a touch smaller than 1:1.
        self.sampler = dev.make("CreateSamplerState", 23, (P,),
                                C.byref(SAMPLER_DESC(0x55, 3, 3, 3, -0.5, 8, 1, (F * 4)(), 0, 1000)))
        self.raster = dev.make("CreateRasterizerState", 22, (P,),
                               C.byref(RASTER_DESC(3, 1, 0, 0, 0, 0, 1, 0, 0, 0)))
        blend = BLEND_DESC()
        blend.targets[0:8] = [1, 5, 6, 1, 2, 1, 1, 15]      # ordinary alpha blending
        self.blend = dev.make("CreateBlendState", 20, (P,), C.byref(blend))

        one = lambda com: C.byref(C.c_void_p(com.ptr))
        ctx.call(24, (U,), 5, result=None)
        ctx.call(11, (P, P, U), self.vs.ptr, None, 0, result=None)
        ctx.call(9, (P, P, U), self.ps.ptr, None, 0, result=None)
        ctx.call(7, (U, U, P), 0, 1, one(self.cbuf), result=None)
        ctx.call(16, (U, U, P), 0, 1, one(self.cbuf), result=None)
        ctx.call(10, (U, U, P), 0, 1, one(self.sampler), result=None)
        ctx.call(43, (P,), self.raster.ptr, result=None)
        ctx.call(35, (P, P, U), self.blend.ptr, None, 0xFFFFFFFF, result=None)
        ctx.call(44, (U, P), 1, C.byref(VIEWPORT(0, 0, self.width, self.height, 0, 1)), result=None)

    def texture(self, w, h, fmt=BGRA, mips=False, pixels=None):
        desc = TEXTURE_DESC(w, h, 0 if mips else 1, 1, fmt, 1, 0, 0, 0x28 if mips else 0x8, 0, 1 if mips else 0)
        init = C.byref(SUBRESOURCE(C.cast(C.c_char_p(pixels), P), w * 4, 0)) if pixels else None
        tex = self.device.make("CreateTexture2D", 5, (P, P), C.byref(desc), init)
        return tex, self.device.make("CreateShaderResourceView", 7, (P, P), tex.ptr, None)

    def set_cursor(self, w, h, pixels):
        for old in (self.cursor_srv, self.cursor_tex):
            if old:
                old.release()
        self.cursor_tex, self.cursor_srv = self.texture(w, h, pixels=pixels)
        self.cursor_size = (w, h)

    def wait(self):
        """Sleep until the display is ready for another frame."""
        k32.WaitForSingleObject(self.wait_handle, 100)

    def begin(self):
        self.ctx.call(33, (U, P, P), 1, C.byref(C.c_void_p(self.target.ptr)), None, result=None)
        self.ctx.call(50, (P, P), self.target.ptr, (F * 4)(0, 0, 0, 1), result=None)

    def _quad(self, srv, matrix, rect, w, h, kind, bend):
        params = PARAMS((F * 16)(*matrix), (F * 4)(*rect), (F * 4)(w, h, kind, bend))
        self.ctx.call(48, (P, U, P, P, U, U), self.cbuf.ptr, 0, None, C.byref(params), 0, 0, result=None)
        self.ctx.call(8, (U, U, P), 0, 1, C.byref(C.c_void_p(srv.ptr)), result=None)
        self.ctx.call(13, (U, U), 66, 0, result=None)

    def draw_panel(self, capture, matrix, w, h, bend=0.0):
        if not capture.srv:
            return
        self._quad(capture.srv, matrix, (0, 0, 1, 1), w, h, 2.0 if capture.turned else 1.0, bend)
        if capture.cursor and self.cursor_srv:
            pw, ph = capture.size[::-1] if capture.turned else capture.size
            x, y = capture.cursor
            cw, ch = self.cursor_size
            self._quad(self.cursor_srv, matrix, (x / pw, y / ph, (x + cw) / pw, (y + ch) / ph), w, h, 0.0, bend)

    def present(self):
        code = self.swap.call(8, (U, U), 1, 0)
        if code < 0:
            raise RenderError("showing the picture", code)

    def save_png(self, path):
        """Save what was just drawn. Call between drawing and present()."""
        desc = TEXTURE_DESC(self.width, self.height, 1, 1, BGRA, 1, 0, 3, 0, 0x20000, 0)
        staging = self.device.make("CreateTexture2D", 5, (P, P), C.byref(desc), None)
        self.ctx.call(47, (P, P), staging.ptr, self.back.ptr, result=None)
        mapped = SUBRESOURCE()
        code = self.ctx.call(14, (P, U, U, U, P), staging.ptr, 0, 1, 0, C.byref(mapped))
        if code < 0:
            raise RenderError("reading the picture", code)
        data = C.string_at(mapped.data, mapped.pitch * self.height)
        self.ctx.call(15, (P, U), staging.ptr, 0, result=None)
        staging.release()
        with open(path, "wb") as f:
            f.write(png_bytes(self.width, self.height, data, mapped.pitch))

    def close(self):
        self.ctx.call(33, (U, P, P), 0, None, None, result=None)
        for item in (self.cursor_srv, self.cursor_tex, self.blend, self.raster, self.sampler, self.cbuf,
                     self.ps, self.vs, self.target, self.back, self.swap, self.ctx, self.device):
            if item:
                item.release()
        k32.CloseHandle(self.wait_handle)
