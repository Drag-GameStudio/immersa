"""Puts changed Python code back into the byte code of a program. Runs in the Python version the program was built with: only that version makes byte code the program understands.

    python -I py_patch.py patch request.json     request: {"modules": [{"name", "script", "code", "old", "new", "out"}], "report"}
    python -I py_patch.py show <code file> [function]

The restored files are outlines: names and arguments are real, every body is "...". In a changed file a body other than "..." replaces the function; "..." leaves it as it is.
A function is replaced inside the original code object of its module, so everything around it (default values, decorators, the order of the code) stays."""
import ast
import dis
import json
import marshal
import sys
import types

FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)
FUTURE = 0
for _n in __import__("__future__").all_feature_names:
    FUTURE |= getattr(__import__("__future__"), _n).compiler_flag

HELPER = '''
def __immersa_add(o, t):
    for k, v in list(vars(t).items()):
        if k in ("__module__", "__dict__", "__weakref__", "__doc__", "__qualname__", "__firstlineno__", "__static_attributes__", "__annotations__", "__annotate__", "__annotate_func__", "__annotations_cache__"):
            continue
        for f in (v, getattr(v, "__func__", None), getattr(v, "fget", None), getattr(v, "fset", None), getattr(v, "__wrapped__", None)):
            for n, c in zip(getattr(getattr(f, "__code__", None), "co_freevars", ()), getattr(f, "__closure__", None) or ()):
                if n == "__class__":
                    c.cell_contents = o
        setattr(o, k, v)
'''


class Problem(Exception):
    pass


def empty(f):
    """The body is only “...” (and a docstring)."""
    return all(isinstance(x, ast.Expr) and isinstance(getattr(x, "value", None), ast.Constant) and (x.value.value is Ellipsis or isinstance(x.value.value, str)) for x in f.body) and any(x.value.value is Ellipsis for x in f.body)


def nested(c):
    return [(i, x) for i, x in enumerate(c.co_consts) if isinstance(x, types.CodeType)]


def is_class(c):
    return "__qualname__" in c.co_names and c.co_argcount == 0


def same(a, b):
    return a.co_code == b.co_code and a.co_names == b.co_names and a.co_varnames == b.co_varnames and len(a.co_consts) == len(b.co_consts) and all(
        same(x, y) if isinstance(x, types.CodeType) and isinstance(y, types.CodeType) else repr(x) == repr(y) for x, y in zip(a.co_consts, b.co_consts))


def refile(c, name):
    return c.replace(co_filename=name, co_consts=tuple(refile(x, name) if isinstance(x, types.CodeType) else x for x in c.co_consts))


def words(c, out=None):
    out = set() if out is None else out
    out |= {n for n in c.co_names if not n.startswith("__")}
    for x in c.co_consts:
        if isinstance(x, types.CodeType):
            words(x, out)
        elif isinstance(x, str) and x and x != c.co_name and "<locals>" not in x:
            out.add(repr(x[:60]))
    return out


class Patch:
    def __init__(self, m, rep):
        self.m, self.rep = m, rep
        with open(m["code"], "rb") as f:
            self.code = marshal.loads(f.read())
        self.old = ast.parse(m["old"]) if m.get("old") is not None else ast.Module(body=[], type_ignores=[])
        self.flags = self.code.co_flags & FUTURE
        self.before, self.after = [], []  # statements to run before and after the module's own code
        self.touched = 0

    def err(self, node, text):
        self.rep["errors"].append("%s(%d): %s" % (self.m["name"], getattr(node, "lineno", 1), text))

    def run(self):
        try:
            new = ast.parse(self.m["new"])
        except SyntaxError as e:
            self.rep["errors"].append("%s(%s): %s" % (self.m["name"], e.lineno, e.msg))
            return
        c = self.block(self.code, new.body, self.old.body, [])
        if self.rep["errors"]:
            return
        c = self.wrap(c)
        with open(self.m["out"], "wb") as f:
            f.write(marshal.dumps(c))

    def block(self, code, new, old, path):
        """One level (module or class): returns the code object with the changed functions in it."""
        consts, kids, seen = list(code.co_consts), nested(code), {}
        was = {}
        for x in old:
            if isinstance(x, FUNC + (ast.ClassDef,)):
                was.setdefault(x.name, []).append(x)
        olds = {ast.dump(x) for x in old if isinstance(x, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign))}
        extra = []
        patches = []
        for x in new:
            if isinstance(x, FUNC + (ast.ClassDef,)):
                k = seen[x.name] = seen.get(x.name, -1) + 1
                hits = [(i, c) for i, c in kids if c.co_name == x.name and is_class(c) == isinstance(x, ast.ClassDef)]
                at = ".".join(path + [x.name])
                if k >= len(hits):
                    if isinstance(x, FUNC) and empty(x):
                        self.err(x, at + ": a new function needs a body")
                    self.rep["added"].append(self.m["name"] + ": " + at)
                    extra.append(x)
                    continue
                i, c = hits[k]
                o = was.get(x.name, [])
                o = o[k] if k < len(o) else None
                if isinstance(x, ast.ClassDef):
                    if o is not None and [ast.dump(b) for b in x.bases + x.keywords + x.decorator_list] != [ast.dump(b) for b in o.bases + o.keywords + o.decorator_list]:
                        self.err(x, at + ": the first line of an existing class cannot be changed. Add a new class instead.")
                    consts[i] = self.block(c, x.body, o.body if o is not None else [], path + [x.name])
                elif not empty(x):
                    if o is not None and ast.dump(x.args) != ast.dump(o.args):
                        self.err(x, at + ": the arguments of an existing function cannot be changed, other code calls it with them. Add a new function instead.")
                        continue
                    if x.decorator_list:
                        self.err(x, at + ": leave the decorators out, the original ones stay in the program")
                        continue
                    r = self.function(x, c, path)
                    if r is not None:
                        consts[i] = r
                        self.touched += 1
                        self.rep["changed"].append(self.m["name"] + ": " + at)
                        lost = sorted(words(c) - words(r))
                        if lost:
                            self.rep["doubts"].append("%s: %s: the original function also used: %s. Leave them out only on purpose." % (self.m["name"], at, ", ".join(lost[:15])))
                continue
            if isinstance(x, (ast.Import, ast.ImportFrom)):
                if ast.dump(x) not in olds and not (isinstance(x, ast.ImportFrom) and x.module == "__future__"):
                    if path:
                        self.err(x, "put new imports at the top of the file")
                    self.before.append(x)
                continue
            if isinstance(x, ast.Expr) and isinstance(x.value, ast.Constant) or isinstance(x, ast.Pass) or ast.dump(x) in olds:
                continue  # docstring, "..."
            if isinstance(x, (ast.Assign, ast.AnnAssign)) and x.value is not None and isinstance(x.targets[0] if isinstance(x, ast.Assign) else x.target, ast.Name):
                name = (x.targets[0] if isinstance(x, ast.Assign) else x.target).id
                if name in code.co_names and self.stored(code, name):
                    patches.append((name, x))
                elif path:
                    extra.append(x)
                else:
                    self.rep["added"].append(self.m["name"] + ": " + name)
                    self.before.append(x) if self.literal(x.value)[0] else self.after.append(x)
                continue
            self.err(x, "only functions, classes, imports and “NAME = value” can be changed here; code that runs when the module is loaded stays as it is")
        gone = [n for n, l in was.items() if seen.get(n, -1) + 1 < len(l)]
        for n in gone:
            self.rep["removed"].append(self.m["name"] + ": " + ".".join(path + [n]) + " (it stays in the program: other code may use it)")
        code = code.replace(co_consts=tuple(consts))
        for name, x in patches:
            code = self.constant(code, name, x, path)
        if extra:
            if path:  # new members of an existing class: made in a class of the same name (private names stay right), then moved
                if self.m["script"]:
                    self.err(extra[0], ".".join(path) + ": nothing can be added to an existing class of the start script. Add a function outside the class.")
                tmp = ast.ClassDef(name=path[-1], bases=[], keywords=[], body=extra, decorator_list=[], type_params=[])
                fn = ast.parse("def __immersa_make():\n    pass\n    return %s\n__immersa_add(%s, __immersa_make())\ndel __immersa_make" % (path[-1], ".".join(path)))
                fn.body[0].body[0] = tmp
                self.after += fn.body
                self.helper = True
            else:
                for x in extra:
                    simple = isinstance(x, FUNC) and not x.decorator_list and all(self.literal(d)[0] for d in x.args.defaults + [k for k in x.args.kw_defaults if k])
                    (self.before if simple or self.m["script"] else self.after).append(x)
        return code

    helper = False

    @staticmethod
    def literal(v):
        try:
            v = ast.literal_eval(v)
        except (ValueError, TypeError, SyntaxError):
            return False, None
        return isinstance(v, (str, bytes, int, float, complex, bool, type(None), tuple)), v

    @staticmethod
    def stored(code, name):
        return any(i.opname in ("STORE_NAME", "STORE_GLOBAL") and i.argval == name for i in dis.get_instructions(code))

    def constant(self, code, name, x, path):
        ok, v = self.literal(x.value)
        ins = [i for i in dis.get_instructions(code) if i.opname not in ("CACHE", "EXTENDED_ARG")]
        at = [k for k, i in enumerate(ins) if i.opname in ("STORE_NAME", "STORE_GLOBAL") and i.argval == name]
        full = ".".join(path + [name])
        if ok and len(at) == 1 and ins[at[0] - 1].opname == "LOAD_CONST":
            i = ins[at[0] - 1]
            self.rep["changed"].append("%s: %s (%s -> %s)" % (self.m["name"], full, repr(i.argval)[:60], repr(v)[:60]))
            self.touched += 1
            consts = list(code.co_consts)
            if sum(1 for j in ins if j.opname.startswith("LOAD_CONST") and j.arg == i.arg) == 1:
                consts[i.arg] = v
                return code.replace(co_consts=tuple(consts))
            if len(consts) < 256 and i.arg < 256:
                consts.append(v)
                b = bytearray(code.co_code)
                b[i.offset + 1] = len(consts) - 1
                return code.replace(co_consts=tuple(consts), co_code=bytes(b))
        if path or self.m["script"]:
            self.err(x, full + ": this value cannot be changed here. Change the functions that use it.")
        else:  # a value the module computes: given again when its own code has run
            self.rep["changed"].append(self.m["name"] + ": " + full)
            self.touched += 1
            self.after.append(x)
        return code

    def function(self, x, orig, path):
        """The new code object of a function, compiled at its place (class names matter for private names and super())."""
        tree = x
        if bool(orig.co_flags & 0x80 or orig.co_flags & 0x200) != isinstance(x, ast.AsyncFunctionDef):
            self.err(x, ".".join(path + [x.name]) + (": the original is “async def”" if not isinstance(x, ast.AsyncFunctionDef) else ": the original is not “async def”"))
            return None
        for n in reversed(path):
            tree = ast.ClassDef(name=n, bases=[], keywords=[], body=[tree], decorator_list=[], type_params=[])
        try:
            c = compile(ast.fix_missing_locations(ast.Module(body=[tree], type_ignores=[])), orig.co_filename, "exec", flags=self.flags, dont_inherit=True, optimize=0)
        except (SyntaxError, ValueError) as e:
            self.err(x, str(e))
            return None
        for n in path + [x.name]:
            c = next(k for _, k in nested(c) if k.co_name == n)
        if c.co_freevars != orig.co_freevars:
            if not c.co_freevars:
                c = c.replace(co_freevars=orig.co_freevars)
            else:
                self.err(x, "%s: super() and __class__ cannot be used here, the original function did not have them. Write super(%s, self)." % (".".join(path + [x.name]), path[-1] if path else "ClassName"))
                return None
        if (orig.co_flags & 0x20) != (c.co_flags & 0x20):
            self.rep["doubts"].append("%s: %s: the original %s a generator (yield), the new one %s" % (self.m["name"], x.name, *(("is", "is not") if orig.co_flags & 0x20 else ("is not", "is"))))
        return refile(c, orig.co_filename)

    def wrap(self, c):
        if not self.before and not self.after:
            return c
        def comp(body):
            return compile(ast.fix_missing_locations(ast.Module(body=body, type_ignores=[])), c.co_filename, "exec", flags=self.flags, dont_inherit=True, optimize=0)
        steps = [comp(self.before)] if self.before else []
        steps.append(c)
        if self.after:
            steps.append(comp((ast.parse(HELPER).body if self.helper else []) + self.after + (ast.parse("del __immersa_add").body if self.helper else [])))
        w = compile("".join("exec('IMMERSA%d', globals())\n" % i for i in range(len(steps))), c.co_filename, "exec", dont_inherit=True)
        return w.replace(co_consts=tuple(steps[int(k[7:])] if isinstance(k, str) and k.startswith("IMMERSA") else k for k in w.co_consts), co_filename=c.co_filename)


def main(a):
    if a[0] == "show":
        with open(a[1], "rb") as f:
            c = marshal.loads(f.read())
        if len(a) > 2 and a[2] == "*":  # the module with everything in it
            dis.dis(c)
            return 0
        for n in a[2].split(".") if len(a) > 2 else []:
            c = next((k for _, k in nested(c) if k.co_name == n), None)
            if c is None:
                print("There is no function " + a[2])
                return 1
        dis.dis(c) if len(a) > 2 else dis.disassemble(c)
        return 0
    with open(a[1], encoding="utf-8") as f:
        rq = json.load(f)
    rep = {"changed": [], "added": [], "removed": [], "warnings": [], "doubts": [], "errors": [], "same": 0}
    for m in rq["modules"]:
        try:
            p = Patch(m, rep)
            p.run()
        except Problem as e:
            rep["errors"].append(str(e))
        except Exception as e:  # noqa: BLE001 - the report must be written whatever happens
            rep["errors"].append("internal: %s: %s: %s" % (m["name"], type(e).__name__, e))
    with open(rq["report"], "w", encoding="utf-8") as f:
        json.dump(rep, f)
    return 1 if rep["errors"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
