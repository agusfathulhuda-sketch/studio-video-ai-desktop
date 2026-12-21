"""Pemeriksa kode perancang benda (Python murni, dipakai aplikasi DAN mesin 3D di dalam Blender).

Benda generasi 2 dirancang Claude sebagai KODE pendek yang memanggil kotak alat `K` (studio3d/pahat.py). Kode itu
dijalankan di dalam Blender, jadi dibatasi ketat: hanya boleh menghitung dan memanggil `K`; tidak boleh mengimpor
apa pun, membuka berkas, menyentuh sistem, atau berputar tanpa akhir.
"""
import ast
import math

MAX_CHARS = 40000
BANNED_NAMES = {"eval", "exec", "compile", "open", "input", "globals", "locals", "vars", "dir", "getattr", "setattr",
                "delattr", "type", "object", "super", "memoryview", "breakpoint", "help", "exit", "quit", "id",
                "classmethod", "staticmethod", "property", "bytearray", "bytes", "callable", "hasattr", "issubclass"}
BANNED_ATTR_PREFIX = ("_", "f_", "gi_", "cr_", "ag_", "tb_", "func_", "co_")
BANNED_ATTRS = {"format", "format_map", "mro", "bm", "mesh"}
BANNED_NODES = (ast.Import, ast.ImportFrom, ast.Global, ast.Nonlocal, ast.ClassDef, ast.With, ast.AsyncWith,
                ast.AsyncFor, ast.AsyncFunctionDef, ast.Try, ast.Raise, ast.While, ast.Delete, ast.Await, ast.Yield,
                ast.YieldFrom, ast.Assert, ast.NamedExpr)
if hasattr(ast, "TryStar"):
    BANNED_NODES += (ast.TryStar,)
if hasattr(ast, "Match"):
    BANNED_NODES += (ast.Match,)


def periksa(kode: str) -> list[str]:
    """Daftar pelanggaran kode perancang benda ([] = aman dijalankan)."""
    if not isinstance(kode, str) or not kode.strip():
        return ["kode kosong"]
    if len(kode) > MAX_CHARS:
        return [f"kode terlalu panjang ({len(kode)} huruf, paling banyak {MAX_CHARS})"]
    try:
        tree = ast.parse(kode)
    except SyntaxError as e:
        return [f"salah tulis di baris {e.lineno}: {e.msg}"]
    bad = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, BANNED_NODES):
            bad.append(f"baris {line}: `{type(node).__name__}` tidak diizinkan (tanpa import, while, try, class, with)")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith(BANNED_ATTR_PREFIX) or node.attr in BANNED_ATTRS:
                bad.append(f"baris {line}: atribut `.{node.attr}` tidak diizinkan")
        elif isinstance(node, ast.Name):
            if node.id.startswith("_") or node.id in BANNED_NAMES:
                bad.append(f"baris {line}: nama `{node.id}` tidak diizinkan")
        elif isinstance(node, (ast.FunctionDef, ast.Lambda)):
            args = node.args
            for a in args.args + args.kwonlyargs + ([args.vararg] if args.vararg else []) + ([args.kwarg] if args.kwarg else []):
                if a.arg.startswith("_"):
                    bad.append(f"baris {line}: nama `{a.arg}` tidak diizinkan")
            if isinstance(node, ast.FunctionDef) and (node.name.startswith("_") or node.decorator_list):
                bad.append(f"baris {line}: fungsi `{node.name}` tidak diizinkan (tanpa garis bawah di depan, tanpa dekorator)")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and "__" in node.value:
            bad.append(f"baris {line}: teks berisi `__` tidak diizinkan")
    return bad[:12]


class Hitungan:
    """Pembatas putaran: `range` yang dipakai kode menghitung jumlah langkahnya (tidak bisa berputar tanpa akhir)."""

    def __init__(self, batas=400000):
        self.sisa = batas

    def range(self, *a):
        r = range(*[int(x) for x in a])
        self.sisa -= len(r)
        if self.sisa < 0:
            raise RuntimeError("terlalu banyak putaran (batas 400.000 langkah): sederhanakan perulangannya")
        return r


def lingkungan(K, benih=0) -> dict:
    """Nama-nama yang tersedia bagi kode perancang: K, fungsi matematika, dan fungsi bawaan yang aman."""
    import random
    hit = Hitungan()
    aman = {"abs": abs, "min": min, "max": max, "round": round, "len": len, "range": hit.range, "enumerate": enumerate,
            "zip": zip, "sum": sum, "sorted": sorted, "reversed": reversed, "list": list, "tuple": tuple, "dict": dict,
            "set": set, "float": float, "int": int, "bool": bool, "str": str, "any": any, "all": all, "pow": pow,
            "divmod": divmod, "map": map, "filter": filter, "isinstance": isinstance, "print": lambda *a, **k: None, "True": True, "False": False,
            "None": None}
    env = {"__builtins__": aman, "K": K, "math": math, "acak": random.Random(benih)}
    for name in ("pi", "tau", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sqrt", "radians", "degrees", "floor",
                 "ceil", "exp", "log", "hypot", "fmod"):
        env[name] = getattr(math, name)
    return env


def jalankan(kode: str, K, benih=0, tambahan=None, nama="<benda>") -> None:
    """Jalankan kode perancang benda dalam lingkungan terbatas. Melempar ValueError kalau kodenya melanggar aturan.
    tambahan = nama lain yang boleh dipakai kodenya (kode panggung video produk: kotak alat panggung `P`)."""
    bad = periksa(kode)
    if bad:
        raise ValueError("kode perancang ditolak: " + "; ".join(bad))
    env = lingkungan(K, benih)
    env.update(tambahan or {})
    exec(compile(kode, nama, "exec"), env)   # noqa: S102 - sudah dibatasi periksa() + lingkungan()
