"""Gerak tokoh yang halus dan alami — Python murni (tanpa Blender), dipakai studio3d/build.py.

Isi:
  Pegas      peredam pegas orde dua: nilai sendi MENGEJAR sasarannya dengan halus, sedikit lewat lalu menetap,
             sehingga tidak ada sendi yang berangkat atau berhenti mendadak.
  ik_kaki    sudut pinggul + lutut + buka-samping supaya pergelangan kaki tepat di titik yang diminta.
  Langkah    perencana langkah dua kaki. Telapak yang menapak DIKUNCI di tanah (tidak meluncur); kaki melangkah
             karena badannya berpindah ATAU berputar, jadi tokoh yang berbalik di tempat ikut melangkah, dan tokoh
             yang berhenti merapatkan kakinya sendiri.
  ketukan    isyarat tangan saat bicara mengikuti waktu tiap kata (bukan ayunan berulang seperti mesin).

Satuan: meter dunia dan radian. Tokoh menghadap -Y lokal; +X lokal = kiri tokoh. Arah hadap h (radian) = putaran
terhadap sumbu Z: depan = (sin h, -cos h), kiri = (cos h, sin h).
"""
import math
import random


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def smooth(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def lerp(a, b, u):
    return a + (b - a) * u


def smin(a, b, r):
    """Nilai terkecil yang peralihannya halus (tanpa sudut tajam) selebar r."""
    if r <= 0:
        return min(a, b)
    h = max(r - abs(a - b), 0.0)
    return min(a, b) - h * h / (4 * r)


class Pegas:
    """Peredam pegas: step(sasaran, dt, hz, zeta). hz = seberapa cepat mengejar; zeta < 1 = sedikit melewati sasaran."""
    __slots__ = ("y", "v")

    def __init__(self, y=0.0):
        self.y, self.v = y, 0.0

    def step(self, x, dt, hz, zeta):
        w = 2 * math.pi * hz
        self.v += (w * w * (x - self.y) - 2 * zeta * w * self.v) * dt
        self.y += self.v * dt
        return self.y


def panjang_kaki(lt, ls, k):
    """Jarak pinggul-pergelangan kalau lutut menekuk k radian."""
    return math.sqrt(lt * lt + ls * ls + 2 * lt * ls * math.cos(k))


def ik_kaki(X, F, Z, lt, ls):
    """Sudut kaki supaya pergelangan berada di (X ke kiri, F ke depan, Z ke atas; Z negatif = di bawah pinggul),
    diukur dari pangkal paha. -> (putar_pinggul_x, tekuk_lutut, buka_samping_y). Di luar jangkauan: diluruskan
    sejauh mungkin ke arah itu."""
    dn = math.hypot(X, Z)
    roll = math.atan2(-X, -Z) if dn > 1e-6 else 0.0
    d = math.hypot(F, dn)
    dc = max(abs(lt - ls) + 0.02, min((lt + ls) * 0.9995, d))
    k = math.pi - math.acos(max(-1.0, min(1.0, (lt * lt + ls * ls - dc * dc) / (2 * lt * ls))))
    alpha = math.atan2(F, dn)
    beta = math.acos(max(-1.0, min(1.0, (lt * lt + dc * dc - ls * ls) / (2 * lt * dc))))
    return -(alpha + beta), k, roll


class Telapak:
    __slots__ = ("x", "y", "yaw", "air", "u", "t0", "dur", "x0", "y0", "yaw0", "p0", "pitch", "lift", "t_land",
                 "toe", "tx", "ty", "tyaw", "h", "l0", "adv")

    def __init__(self, x, y, yaw):
        self.x, self.y, self.yaw = x, y, yaw
        self.air, self.u, self.t0, self.dur = False, 0.0, 0.0, 0.3
        self.x0, self.y0, self.yaw0, self.p0 = x, y, yaw, 0.0
        self.pitch, self.lift, self.t_land, self.toe = 0.0, 0.0, -9.0, 0.0
        self.tx, self.ty, self.tyaw, self.h, self.l0 = x, y, yaw, 0.05, 0.0
        self.adv = 0.0      # pergelangan maju saat tumit terangkat (telapak bertumpu di ujung kaki)


class Langkah:
    """Perencana langkah. pos(t) -> (x, y): posisi badan yang dijadwalkan naskah (boleh ditanya untuk waktu depan).

    update(t, dt, hadap, hadap_tuju, lari) -> {"L": Telapak, "R": Telapak}; tiap Telapak: x, y (pergelangan, dunia),
    lift (tinggi di atas posisi menapak rata), pitch (+ = ujung kaki turun), yaw (arah telapak, dunia), air.
    """

    def __init__(self, pos, s, legx, leg, seed):
        self.pos, self.s = pos, float(s)
        r = random.Random(int(seed * 977) + 5)
        self.w = (legx + 0.010 + 0.014 * r.random()) * s      # setengah lebar pijakan: sedikit lebih lebar dari pinggul
        self.L = leg * s
        self.turn = math.radians(6.0 + 8.0 * r.random())      # ujung kaki sedikit membuka ke luar
        self.fore = (r.random() - 0.5) * 0.06 * s             # satu kaki sedikit lebih depan (tidak berdiri seperti tentara)
        self.f = None
        self.last = "R" if r.random() < 0.5 else "L"
        self.t_land = -9.0
        self.speed = 0.0
        self.vel = (0.0, 0.0)
        self.log = []                                         # (detik, kaki, "angkat"/"tapak") untuk pemeriksaan
        self.pendek = 1.0                                     # < 1 = langkah lebih kecil (rok panjang, sarung)

    def home(self, side, p, h):
        sg = 1.0 if side == "L" else -1.0
        cx, sx = math.cos(h), math.sin(h)
        return (p[0] + cx * sg * self.w + sx * sg * self.fore, p[1] + sx * sg * self.w - cx * sg * self.fore,
                h + sg * self.turn)

    def _gait(self, speed, rw):
        L = self.L
        vn = lerp(2.6, 5.6, rw) * L                           # laju wajar: jalan ±1,5 m/dtk, lari ±3,2 (kaki 0,57 m)
        k = max(0.45, min(1.2, speed / vn))
        stride = lerp(1.02, 1.85, rw) * L * k ** 0.55 * self.pendek   # panjang satu langkah
        T = stride / max(speed, 0.3 * vn)                     # lama satu langkah
        if rw < 0.5:
            tsw = min(0.48, max(0.2, 0.95 * T))               # jalan: kaki belakang berangkat begitu kaki depan mendarat
        else:
            tsw = min(0.55, max(0.24, 1.45 * T))              # lari: ada saat kedua kaki melayang
        return vn, stride, T, tsw

    def _target(self, side, t_land, hf, T, rw):
        """Titik mendarat: posisi berdiri kaki itu pada saat mendarat, digeser ke depan sejauh perjalanan badan
        selama hampir setengah langkah berikutnya -> badan melewati kaki di tengah tumpuan, kaki belakang masih bisa
        menjangkau dengan tumit terangkat, dan langkah terakhir sebelum berhenti otomatis mendarat rapat di bawah
        badan (karena badan tidak berjalan lagi sesudahnya)."""
        pf = self.pos(t_land)
        pa = self.pos(t_land + (0.37 if rw < 0.5 else 0.3) * T)
        hx, hy, hyaw = self.home(side, pf, hf)
        dx, dy = pa[0] - pf[0], pa[1] - pf[1]
        d, m = math.hypot(dx, dy), lerp(0.5, 0.3, rw) * self.L   # lari: kaki mendarat hampir di bawah badan
        if d > m:
            dx, dy = dx * m / d, dy * m / d
        return hx + dx, hy + dy, hyaw

    def update(self, t, dt, heading, target, rw):
        p = self.pos(t)
        if self.f is None:
            self.f = {sd: Telapak(*self.home(sd, p, heading)) for sd in ("L", "R")}
        q = self.pos(t + 0.04)
        vx, vy = (q[0] - p[0]) / 0.04, (q[1] - p[1]) / 0.04
        speed = math.hypot(vx, vy)
        self.speed, self.vel = speed, (vx, vy)
        a, b = self.pos(t + 0.12), self.pos(t + 0.22)         # laju sebentar lagi: irama langkah mendahului percepatan
        ahead = math.hypot(b[0] - a[0], b[1] - a[1]) / 0.1
        vn, stride, T, tsw = self._gait(max(speed, ahead), rw)
        moving = max(speed, ahead) > 0.1 * vn
        if not moving:
            T = tsw = 0.24                                    # langkah di tempat (berputar, merapikan kaki)
        hf = heading + max(-1.0, min(1.0, wrap(target - heading)))
        fwd = (math.sin(heading), -math.cos(heading))
        L = self.L

        # --- kaki yang sedang melangkah
        for sd in ("L", "R"):
            f = self.f[sd]
            if not f.air:
                continue
            f.u = (t - f.t0) / f.dur
            if f.u < 0.72:                                    # sasaran masih boleh menyesuaikan (laju berubah)
                f.tx, f.ty, f.tyaw = self._target(sd, f.t0 + f.dur, hf, T, rw)
            if f.u >= 1.0:
                f.x, f.y, f.yaw = f.tx, f.ty, f.tyaw
                f.air, f.u, f.lift, f.t_land = False, 0.0, 0.0, t
                f.pitch = -f.toe
                self.t_land = t
                self.log.append((t, sd, "tapak"))
                continue
            # kaki yang lepas langsung ikut maju bersama badan (tidak tertinggal lalu tersentak), mendarat dengan lembut
            k = 0.7 * smooth(f.u) + 0.3 * f.u * (2.0 - f.u)
            f.x, f.y = lerp(f.x0, f.tx, k), lerp(f.y0, f.ty, k)
            f.yaw = f.yaw0 + wrap(f.tyaw - f.yaw0) * k
            # tinggi pergelangan bersambung mulus: dari tumit yang terangkat saat lepas -> busur ayunan -> tumit mendarat
            f.lift = (f.l0 * (1.0 - smooth((f.u - 0.2) / 0.5)) + f.h * math.sin(math.pi * f.u) ** 2
                      + 0.05 * math.sin(f.toe) * self.s * smooth((f.u - 0.55) / 0.45))
            # ujung kaki menjuntai saat lepas, lalu terangkat menjelang tumit mendarat
            f.pitch = lerp(f.p0 + math.radians(8) * math.sin(math.pi * min(1.0, f.u / 0.35)), -f.toe,
                           smooth((f.u - 0.2) / 0.7))
            f.adv = 0.105 * (1.0 - math.cos(max(0.0, f.pitch))) * self.s

        # --- kaki yang menapak: telapak rata, tumit terangkat saat kaki tertinggal di belakang badan
        forced = None
        for sd in ("L", "R"):
            f = self.f[sd]
            if f.air:
                continue
            behind = -((f.x - p[0]) * fwd[0] + (f.y - p[1]) * fwd[1])
            # tumit terangkat makin tinggi selagi kaki tertinggal: lutut sempat menekuk sebelum kaki lepas (alami),
            # dan kaki belakang menjangkau lebih jauh sehingga pinggul tidak perlu turun banyak tiap langkah
            b_ = smooth((behind - 0.12 * L) / (0.5 * L)) * min(1.0, speed / (0.35 * vn))
            heel = math.radians(lerp(52.0, 60.0, rw)) * b_
            strike = -f.toe * (1.0 - smooth((t - f.t_land) / 0.1))
            f.pitch = heel + strike
            f.lift = (0.105 * math.sin(max(0.0, f.pitch)) + 0.05 * math.sin(max(0.0, -f.pitch))) * self.s
            f.adv = 0.105 * (1.0 - math.cos(max(0.0, f.pitch))) * self.s
            if moving and behind > lerp(0.64, 0.68, rw) * L and (forced is None or behind > forced[1]):
                forced = (sd, behind)                         # hampir di luar jangkauan: harus berangkat sekarang

        # --- perlu melangkah?
        air = [sd for sd in ("L", "R") if self.f[sd].air]
        if rw < 0.5 or not moving:
            ok = not air and (t - self.t_land) >= (0.0 if moving else 0.09)
        else:
            o = self.f[air[0]] if len(air) == 1 else None       # lari: berangkat satu langkah setelah kaki lain
            ok = (not air) or (o is not None and o.u >= min(0.9, T / o.dur))
        best = None
        if ok:
            need_best = 1.0
            for sd in ("L", "R"):
                f = self.f[sd]
                if f.air or t - f.t_land < (0.07 if moving else 0.12):   # baru mendarat: menumpu dulu
                    continue
                tx, ty, tyaw = self._target(sd, t + tsw, hf, T, rw)
                need = math.hypot(tx - f.x, ty - f.y) / (0.17 * L) + abs(wrap(tyaw - f.yaw)) / math.radians(27)
                if moving:
                    need *= 3.0
                if sd != self.last:
                    need *= 1.08                              # seri: bergantian kaki
                if need > need_best:
                    best, need_best = sd, need
        if best is None and forced:
            best = forced[0]
        if best:
            f = self.f[best]
            dur = tsw
            if rw >= 0.5 and moving:                          # lari: mendarat satu langkah setelah kaki yang lain
                o = self.f["R" if best == "L" else "L"]
                land = o.t0 + o.dur if o.air else o.t_land
                if land > t - 1.0:
                    dur = min(0.55, max(0.26, land + T - t))
            f.air, f.u, f.t0, f.dur = True, 0.0, t, dur
            f.x0, f.y0, f.yaw0, f.p0, f.l0 = f.x, f.y, f.yaw, f.pitch, f.lift
            f.tx, f.ty, f.tyaw = self._target(best, t + dur, hf, T, rw)
            far = min(1.0, math.hypot(f.tx - f.x, f.ty - f.y) / (0.8 * L))
            f.h = L * lerp(0.05 + 0.1 * far, 0.2 + 0.12 * far, rw) * (0.5 + 0.5 * self.pendek)
            f.toe = math.radians(13.0) * min(1.0, max(speed, ahead) / (0.5 * vn))   # tumit dulu hanya kalau maju
            self.last = best
            self.log.append((t, best, "angkat"))
        return self.f


def ketukan(t, words, seed, tempo=0.4):
    """Isyarat bicara: (tekanan 0..1, nomor frasa). Tekanan naik cepat pada kata yang ditekankan (±tiap 2-3 kata)
    lalu turun pelan; tanpa daftar kata dipakai ketukan semu tiap `tempo` detik."""
    if not words:
        k = math.floor(t / tempo)
        words = [((k + j) * tempo, (k + j + 0.8) * tempo) for j in (-2, -1, 0)]
        idx0 = k - 2
    else:
        idx0 = 0
    si = int(seed * 13) % 3
    beat, n = 0.0, 0
    for i, (ws, _we) in enumerate(words):
        if ws <= t + 0.06:
            n = i + idx0
        if (i + idx0 + si) % 3 == 1 and len(words) > 2:
            continue
        x = t - (ws - 0.09)
        if 0.0 < x < 0.66:
            v = smooth(x / 0.17) if x < 0.17 else 1.0 - smooth((x - 0.17) / 0.49)
            beat = max(beat, v * (0.7 + 0.3 * math.sin(1.7 * (i + idx0) + seed)))
    return beat, (n + si) // 5


def kaki_badan(feet, p, heading, s, legx, lt, ls, az, dxp, tilt_b, kmin, soft, pel, dt):
    """Dari pijakan (dunia) ke sudut kedua kaki + tinggi pinggul (satuan lokal tokoh, sebelum diskalakan).

    az = tinggi pergelangan kaki saat telapak rata; dxp = geser pinggul ke samping; tilt_b = miring pinggul (radian,
    + = pinggul kiri turun); kmin = tekukan lutut paling kecil; soft = lebar peralihan halus antara dua kaki;
    pel = Pegas tinggi pinggul. -> dict: h?x, k?, roll?, f?, yaw?, hz? (naik-turun pangkal paha), th? (kaki ke depan,
    radian), sw? (0..1 seberapa terangkat), pz (tinggi pangkal paha), cx (titik tumpu ke samping, lokal).
    """
    ch, sh = math.cos(heading), math.sin(heading)
    loc, cons, firm, sup = {}, [], [], []
    lmax = panjang_kaki(lt, ls, kmin)
    for side, sg in (("L", 1.0), ("R", -1.0)):
        f = feet[side]
        dx = (f.x + f.adv * math.sin(f.yaw) - p[0]) / s
        dy = (f.y - f.adv * math.cos(f.yaw) - p[1]) / s
        lx, fw = dx * ch + dy * sh, dx * sh - dy * ch
        hz = -sg * legx * math.sin(tilt_b)
        X, z = lx - (sg * legx + dxp), az + f.lift / s
        loc[side] = (X, fw, z, hz, f)
        c = z - hz + math.sqrt(max(0.0025, lmax * lmax - X * X - fw * fw))
        if f.air:     # kaki yang akan mendarat: pinggul sudah turun menyambutnya (bukan tersentak saat menapak)
            c += 0.25 * (1.0 - smooth((f.u - 0.15) / 0.6))
        else:
            firm.append(c)
            sup.append(lx)
        cons.append(c)
    raw = min(smin(cons[0], cons[1], soft), az + (lt + ls) * 0.992)   # melayang (lari): badan terangkat
    pz = pel.step(raw, dt, 9.0, 1.0)
    if pz > min(cons):                       # pinggul tidak pernah lebih tinggi daripada jangkauan kaki
        pz = pel.y = min(cons)
        pel.v = min(pel.v, 0.0)
    out = {"pz": pz, "cx": sum(sup) / len(sup) if sup else 0.0}
    for side in ("L", "R"):
        X, fw, z, hz, f = loc[side]
        hx, k, roll = ik_kaki(X, fw, z - (pz + hz), lt, ls)
        out["h" + side + "x"], out["k" + side], out["roll" + side] = hx, k, roll
        out["f" + side] = f.pitch
        out["yaw" + side] = max(-0.95, min(0.95, wrap(f.yaw - heading)))
        out["hz" + side] = hz
        out["th" + side] = math.atan2(fw, max(1e-3, pz + hz - z))
        out["sw" + side] = min(1.0, f.lift / max(f.h, 1e-3)) if f.air else 0.0
    return out
