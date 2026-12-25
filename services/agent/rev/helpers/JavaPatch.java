// Puts changed Java code back into a compiled program (.jar). The same idea as NetPatch.cs: the restored file and the changed one are compared member by member,
// the changed files are compiled with the bodies of all unchanged members cut out, and only the changed and new members are moved into the original classes.
// Usage: java JavaPatch.java request.json   (needs only the JDK: its compiler and java.lang.classfile). Writes {class file: bytes} into a folder and report.json.
import com.sun.source.tree.*;
import com.sun.source.util.*;
import java.io.*;
import java.lang.classfile.*;
import java.lang.classfile.attribute.*;
import java.lang.classfile.constantpool.*;
import java.lang.classfile.instruction.*;
import java.lang.constant.*;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.function.*;
import java.util.stream.*;
import java.util.zip.*;
import javax.lang.model.element.*;
import javax.tools.*;

public class JavaPatch {
    static final String MARK = "immersa_changed_";
    static final List<String> changed = new ArrayList<>(), added = new ArrayList<>(), removed = new ArrayList<>(), warnings = new ArrayList<>(), doubts = new ArrayList<>(), errors = new ArrayList<>();
    static int same;

    record Req(Path original, Path out, Path report, List<Path> cp, List<String[]> files) {}
    static class Stop extends RuntimeException { Stop(String m) { super(m); } }

    public static void main(String[] a) throws Exception {
        // the request: lines "key<TAB>value"; files: "file<TAB>name<TAB>path of the restored file or -<TAB>path of the changed file"
        Path o = null, out = null, rep = null; var cp = new ArrayList<Path>(); var files = new ArrayList<String[]>();
        for (String l : Files.readAllLines(Path.of(a[0]))) {
            String[] p = l.split("\t");
            switch (p[0]) { case "original" -> o = Path.of(p[1]); case "out" -> out = Path.of(p[1]); case "report" -> rep = Path.of(p[1]); case "cp" -> cp.add(Path.of(p[1])); case "file" -> files.add(new String[]{p[1], p[2], p[3]}); default -> {} }
        }
        var rq = new Req(o, out, rep, cp, files);
        try { run(rq); }
        catch (Stop e) { errors.add(e.getMessage()); }
        catch (RuntimeException | IOException e) { errors.add("internal: " + e + " " + Arrays.stream(e.getStackTrace()).limit(4).map(Object::toString).collect(Collectors.joining(" < "))); }
        var j = new StringBuilder("{");
        String[] n = {"changed", "added", "removed", "warnings", "doubts", "errors"}; List<List<String>> v = List.of(changed, added, removed, warnings, doubts, errors);
        for (int i = 0; i < 6; i++) j.append('"').append(n[i]).append("\":[").append(v.get(i).stream().map(JavaPatch::q).collect(Collectors.joining(","))).append("],");
        Files.writeString(rep, j.append("\"same\":").append(same).append("}"));
        System.exit(errors.isEmpty() ? 0 : 1);
    }
    static String q(String s) {
        var b = new StringBuilder("\"");
        for (char c : s.toCharArray()) { if (c == '"' || c == '\\') b.append('\\').append(c); else if (c < 32) b.append(String.format("\\u%04x", (int) c)); else b.append(c); }
        return b.append('"').toString();
    }

    // ---------- 1. what was changed
    static class Src extends SimpleJavaFileObject {
        final String text;
        Src(String name, String text) { super(URI.create("mem:///" + name.replace(' ', '_').replace("\\", "/")), Kind.SOURCE); this.text = text; }
        @Override public CharSequence getCharContent(boolean i) { return text; }
        @Override public boolean isNameCompatible(String n, Kind k) { return true; }
    }
    record Edit(int from, int to, String put) {}
    /** Of one class: the keys of the members to take from the new code. */
    static class Want { boolean whole, init, sinit; Set<String> methods = new HashSet<>(), fields = new HashSet<>(); }
    static final Map<String, Want> want = new LinkedHashMap<>(); // binary name (a/b/C$D)
    static final JavaCompiler JAVAC = ToolProvider.getSystemJavaCompiler();

    static CompilationUnitTree parse(String name, String text, List<Diagnostic<? extends JavaFileObject>> diag, SourcePositions[] pos) throws IOException {
        var dc = new DiagnosticCollector<JavaFileObject>();
        var t = (JavacTask) JAVAC.getTask(null, null, dc, List.of("-proc:none"), null, List.of(new Src(name, text)));
        var u = t.parse().iterator().next();
        pos[0] = Trees.instance(t).getSourcePositions();
        if (diag != null) diag.addAll(dc.getDiagnostics());
        return u;
    }
    static class File1 {
        String name, text; CompilationUnitTree unit; SourcePositions pos; List<Edit> ed = new ArrayList<>();
        int at(Tree t) { return (int) pos.getStartPosition(unit, t); }
        int end(Tree t) { return (int) pos.getEndPosition(unit, t); }
        long line(Tree t) { return unit.getLineMap().getLineNumber(at(t)); }
        void err(Tree t, String m) { errors.add(name + "(" + line(t) + "): " + m); }
        void blank(int a, int b, String put) { ed.add(new Edit(a, b, put + "\n".repeat((int) text.substring(a, b).chars().filter(c -> c == '\n').count()))); }
    }
    static String key(Tree m) {
        if (m instanceof MethodTree x) return "M" + x.getName() + "(" + x.getParameters().stream().map(p -> p.getType().toString()).collect(Collectors.joining(",")) + ")";
        if (m instanceof VariableTree x) return "F" + x.getName();
        if (m instanceof BlockTree x) return x.isStatic() ? "S" : "I";
        return "T" + ((ClassTree) m).getSimpleName();
    }
    static Map<String, Tree> members(ClassTree c) {
        var r = new LinkedHashMap<String, Tree>();
        int n = 0;
        for (Tree m : c.getMembers()) { var k = key(m); if (r.containsKey(k)) k += "#" + ++n; r.put(k, m); }
        return r;
    }
    static boolean isStatic(Tree m, boolean iface) { return iface || (m instanceof VariableTree v ? v.getModifiers().getFlags().contains(Modifier.STATIC) : m instanceof BlockTree b && b.isStatic()); }
    static boolean enumConst(File1 f, VariableTree v, ClassTree c) { return c.getKind() == Tree.Kind.ENUM && v.getInitializer() instanceof NewClassTree && !f.text.substring(f.at(v), Math.min(f.text.length(), f.at(v) + v.toString().length())).contains("="); }
    static String head(ClassTree c) { return c.getKind() + " " + flags(c.getModifiers()) + c.getSimpleName() + c.getTypeParameters() + c.getExtendsClause() + c.getImplementsClause() + c.getPermitsClause(); }
    static String flags(ModifiersTree m) { return new TreeSet<>(m.getFlags()) + " "; }

    static Set<String> force; static final Set<String> hit = new HashSet<>(); // force: take exactly these members as changed
    static boolean differs(String bin, String k, Tree p, Tree m) {
        if (force != null) return force.contains(bin + "|" + k);
        boolean d = p == null || !p.toString().equals(m.toString());
        if (d && p != null) hit.add(bin + "|" + k);
        return d;
    }

    static void diff(File1 f, ClassTree c, ClassTree o, String bin, boolean top) {
        var w = want.computeIfAbsent(bin, k -> new Want());
        if (o == null) { w.whole = true; added.add(bin.replace('/', '.')); inner(c, bin, x -> want.computeIfAbsent(x, k -> new Want()).whole = true); return; }
        if (!head(c).equals(head(o))) { f.err(c, bin.replace('/', '.') + ": the first line of a class (its name, base classes, parameters) cannot be changed. Add a new class instead."); return; }
        boolean iface = c.getKind() == Tree.Kind.INTERFACE || c.getKind() == Tree.Kind.ANNOTATION_TYPE;
        var old = members(o); var now = members(c);
        boolean init = false, sinit = false;
        for (var e : now.entrySet()) {
            Tree m = e.getValue(), p = old.get(e.getKey());
            if (m instanceof ClassTree) continue;
            if (!differs(bin, e.getKey(), p, m)) continue;
            boolean en = m instanceof VariableTree v && c.getKind() == Tree.Kind.ENUM && v.getModifiers().getFlags().contains(Modifier.STATIC) && v.getType().toString().endsWith(c.getSimpleName().toString()) && v.getInitializer() instanceof NewClassTree;
            if (en) { f.err(m, bin.replace('/', '.') + ": the constants of an existing enum cannot be changed. Add a new class."); return; }
            if (m instanceof BlockTree b) { if (b.isStatic()) sinit = true; else init = true; }
            if (m instanceof VariableTree v && (v.getInitializer() != null || p instanceof VariableTree q && q.getInitializer() != null)) { if (isStatic(m, iface)) sinit = true; else init = true; }
        }
        for (var e : old.entrySet()) if (!now.containsKey(e.getKey())) {
            if (e.getValue() instanceof BlockTree b) { if (b.isStatic()) sinit = true; else init = true; }
            else removed.add(bin.replace('/', '.') + "." + e.getKey().substring(1) + " (it stays in the program: other code may use it)");
        }
        boolean ctorChanged = false;
        for (var e : now.entrySet()) if (e.getValue() instanceof MethodTree x && x.getReturnType() == null && differs(bin, e.getKey(), old.get(e.getKey()), x)) ctorChanged = true;
        boolean keepI = init || ctorChanged;
        w.init = init; w.sinit = sinit;
        for (var e : now.entrySet()) {
            Tree m = e.getValue(), p = old.get(e.getKey());
            String show = bin.replace('/', '.') + "." + e.getKey().substring(1);
            if (m instanceof ClassTree x) { diff(f, x, (ClassTree) p, bin + "$" + x.getSimpleName(), false); continue; }
            boolean diff = differs(bin, e.getKey(), p, m);
            if (diff && !(m instanceof BlockTree)) (p == null ? added : changed).add(show);
            if (diff && m instanceof BlockTree) changed.add(bin.replace('/', '.') + " (code that runs when the class is loaded or created)");
            switch (m) {
                case VariableTree v -> {
                    if (p != null && diff && (!v.getType().toString().equals(((VariableTree) p).getType().toString()) || !flags(v.getModifiers()).equals(flags(((VariableTree) p).getModifiers())))) { f.err(m, show + ": the type or the words before it (static, final…) cannot be changed. Add a new field instead."); continue; }
                    if (diff) w.fields.add(v.getName().toString());
                    boolean st = isStatic(m, iface);
                    if (p != null && diff && v.getModifiers().getFlags().contains(Modifier.FINAL) && v.getInitializer() instanceof LiteralTree) warnings.add(show + " is a constant: the compiler copied its old value into every method that uses it. Those methods must be changed too.");
                    if (iface || c.getKind() == Tree.Kind.ENUM && v.getInitializer() instanceof NewClassTree && st) continue; // an interface field and an enum constant cannot be without a value
                    if (!(st ? sinit : keepI) && !(v.getInitializer() instanceof LiteralTree)) {
                        // without its value a final field would be an error, so “final” goes too: only here, the original field stays as it is
                        int a = f.at(v), z = f.end(v), nm = f.text.indexOf(v.getName().toString(), v.getType() == null ? a : f.end(v.getType()));
                        var mods = f.text.substring(a, f.at(v.getType()));
                        var hit = java.util.regex.Pattern.compile("\\bfinal\\b").matcher(mods);
                        if (hit.find()) f.ed.add(new Edit(a + hit.start(), a + hit.end(), "     "));
                        if (v.getInitializer() != null) f.blank(nm + v.getName().length(), z, ";");
                    }
                }
                case BlockTree b -> { if (!(b.isStatic() ? sinit : keepI)) f.blank(f.at(b), f.end(b), b.isStatic() ? "static {}" : "{}"); }
                case MethodTree x -> {
                    boolean ctor = x.getReturnType() == null;
                    if (p != null && diff) {
                        var y = (MethodTree) p;
                        if (!String.valueOf(x.getReturnType()).equals(String.valueOf(y.getReturnType())) || !flags(x.getModifiers()).equals(flags(y.getModifiers()))) { f.err(m, show + ": the type or the words before it (static, public…) cannot be changed, other code is compiled against them. Add a new method instead."); continue; }
                    }
                    if (p == null && iface && x.getBody() == null) { f.err(m, show + ": nothing can be added to an existing interface, the classes that implement it do not have it."); continue; }
                    boolean calls = ctor && first(x, "this");
                    if (diff || ctor && init && !calls) { w.methods.add(mkey(x)); if (!diff) changed.add(show + " (gives the fields their values)"); }
                    else if (x.getBody() != null) {
                        int a = f.at(x.getBody()), z = f.end(x.getBody());
                        if (ctor && (first(x, "this") || first(x, "super"))) { int k = f.end(x.getBody().getStatements().get(0)); f.blank(k, z, "throw null;}"); }
                        else f.blank(a, z, "{throw null;}");
                    }
                }
                default -> {}
            }
        }
    }
    static boolean first(MethodTree m, String what) {
        return m.getBody() != null && !m.getBody().getStatements().isEmpty() && m.getBody().getStatements().get(0) instanceof ExpressionStatementTree e && e.getExpression() instanceof MethodInvocationTree i && (i.getMethodSelect().toString().equals(what) || i.getMethodSelect().toString().endsWith("." + what));
    }
    static void inner(ClassTree c, String bin, Consumer<String> f) { for (Tree m : c.getMembers()) if (m instanceof ClassTree x) { f.accept(bin + "$" + x.getSimpleName()); inner(x, bin + "$" + x.getSimpleName(), f); } }
    /** Name and simple parameter types: enough to find the compiled method among the few of one class. */
    static String mkey(MethodTree m) {
        return (m.getReturnType() == null ? "<init>" : m.getName().toString()) + "(" + m.getParameters().stream().map(p -> f(p.getType().toString()) + (p.toString().contains("...") && !p.getType().toString().contains("[") ? "[]" : "")).collect(Collectors.joining(",")) + ")";
    }
    static String f(String t) { t = t.replaceAll("@[\\w.]+(\\([^)]*\\))?\\s*", ""); int d = 0; var b = new StringBuilder(); for (char c : t.toCharArray()) { if (c == '<') d++; else if (c == '>') d--; else if (d == 0 && c != ' ') b.append(c); } t = b.toString(); int i = t.lastIndexOf('.'); return i < 0 ? t : t.substring(i + 1); }

    // ---------- 2. compiling
    static Map<String, byte[]> compile(Req rq, List<File1> files, int release) throws IOException {
        var out = new HashMap<String, byte[]>();
        var dc = new DiagnosticCollector<JavaFileObject>();
        try (var std = JAVAC.getStandardFileManager(null, null, StandardCharsets.UTF_8)) {
            var cp = new ArrayList<Path>(); cp.add(rq.original); cp.addAll(rq.cp);
            std.setLocationFromPaths(StandardLocation.CLASS_PATH, cp);
            var fm = new ForwardingJavaFileManager<StandardJavaFileManager>(std) {
                @Override public JavaFileObject getJavaFileForOutput(Location l, String cls, JavaFileObject.Kind k, FileObject s) {
                    return new SimpleJavaFileObject(URI.create("mem:///" + cls.replace('.', '/') + ".class"), k) { @Override public OutputStream openOutputStream() { return new ByteArrayOutputStream() { @Override public void close() { out.put(cls.replace('.', '/'), toByteArray()); } }; } };
                }
            };
            var src = new ArrayList<JavaFileObject>();
            for (var f : files) {
                f.ed.sort(Comparator.comparingInt(Edit::from).thenComparingInt(Edit::to));
                var b = new StringBuilder(); int at = 0;
                for (var e : f.ed) { b.append(f.text, at, e.from).append(e.put); at = e.to; }
                src.add(new Src(f.name, b.append(f.text.substring(at)).toString()));
            }
            var ok = JAVAC.getTask(null, fm, dc, List.of("-proc:none", "-nowarn", "-g:vars", "-parameters", "--release", "" + release, "-Xmaxerrs", "40"), null, src).call();
            if (!ok) for (var d : dc.getDiagnostics()) if (d.getKind() == Diagnostic.Kind.ERROR) errors.add((d.getSource() == null ? "" : d.getSource().toUri().getPath().substring(1) + "(" + d.getLineNumber() + "): ") + d.getMessage(Locale.ENGLISH).replace('\n', ' '));
        }
        return out;
    }

    // ---------- 3. merging
    static final Map<String, byte[]> orig = new HashMap<>();
    static final Map<String, String> renamed = new HashMap<>(); // classes made by the compiler for the new code (A$1) get names of their own
    static final Map<String, String> synth = new HashMap<>();   // the same for its methods (lambda$x$0, access$000): "class.name descriptor" -> new name

    static String pkey(MethodModel m) { return m.methodName().stringValue() + "(" + m.methodTypeSymbol().parameterList().stream().map(d -> f(simple(d))).collect(Collectors.joining(",")) + ")"; }
    static String simple(ClassDesc d) { var s = d.displayName(); int i = Math.max(s.lastIndexOf('.'), s.lastIndexOf('$')); return i < 0 ? s : s.substring(i + 1); }

    static void run(Req rq) throws IOException {
        try (var z = new ZipFile(rq.original.toFile())) { for (var e : Collections.list(z.entries())) if (e.getName().endsWith(".class") && !e.getName().startsWith("META-INF/")) try (var in = z.getInputStream(e)) { orig.put(e.getName().substring(0, e.getName().length() - 6), in.readAllBytes()); } }
        var files = read(rq, false);
        if (!errors.isEmpty()) return;
        want.values().removeIf(w -> !w.whole && !w.init && !w.sinit && w.methods.isEmpty() && w.fields.isEmpty());
        if (want.isEmpty()) { warnings.add("no code was changed"); same = orig.values().stream().mapToInt(b -> ClassFile.of().parse(b).methods().size()).sum(); return; }
        int major = 52;
        for (var w : want.keySet()) { var b = orig.get(w); if (b != null) major = Math.max(major, ClassFile.of().parse(b).majorVersion()); }
        if (want.values().stream().allMatch(w -> w.whole)) major = Math.max(major, orig.values().stream().mapToInt(b -> ClassFile.of().parse(b).majorVersion()).max().orElse(52));
        int release = Math.min(major - 44, Runtime.version().feature());
        var fresh = compile(rq, files, release);
        if (!errors.isEmpty()) return;
        merge(rq, fresh);
        doubt(rq, release);
    }

    static List<File1> read(Req rq, boolean restored) throws IOException {
        var files = new ArrayList<File1>();
        for (var s : rq.files) {
            if (restored && s[1].equals("-")) continue;
            var f = new File1(); f.name = s[0]; f.text = Files.readString(Path.of(s[restored ? 1 : 2])).replace("\r\n", "\n");
            var diag = new ArrayList<Diagnostic<? extends JavaFileObject>>(); var sp = new SourcePositions[1];
            f.unit = parse(f.name, f.text, diag, sp); f.pos = sp[0];
            boolean bad = false;
            for (var d : diag) if (d.getKind() == Diagnostic.Kind.ERROR) { errors.add(f.name + "(" + d.getLineNumber() + "): " + d.getMessage(Locale.ENGLISH).replace('\n', ' ')); bad = true; }
            if (bad) continue;
            var old = new HashMap<String, ClassTree>();
            if (!s[1].equals("-")) for (Tree t : parse(f.name, Files.readString(Path.of(s[1])).replace("\r\n", "\n"), null, new SourcePositions[1]).getTypeDecls()) if (t instanceof ClassTree c) old.put(c.getSimpleName().toString(), c);
            var pkg = f.unit.getPackageName() == null ? "" : f.unit.getPackageName().toString().replace('.', '/') + "/";
            for (Tree t : f.unit.getTypeDecls()) if (t instanceof ClassTree c) {
                var bin = pkg + c.getSimpleName();
                var o = old.get(c.getSimpleName().toString());
                if (o != null && !orig.containsKey(bin)) throw new Stop(f.name + ": class " + bin.replace('/', '.') + " is not in the program under this name (the decompiler renamed it), so it cannot be put back.");
                if (o == null && orig.containsKey(bin)) throw new Stop(f.name + ": there is already a class " + bin.replace('/', '.') + " in the program. Change its restored file.");
                diff(f, c, o, bin, true);
            }
            files.add(f);
        }
        return files;
    }

    /** The restored text of every changed method is compiled as well and compared with the original: a mistake of the decompiler would otherwise come into the program together with the change. */
    static void doubt(Req rq, int release) throws IOException {
        if (hit.isEmpty()) return;
        var keep = List.of(List.copyOf(changed), List.copyOf(added), List.copyOf(removed), List.copyOf(warnings));
        force = Set.copyOf(hit); want.clear(); renamed.clear(); synth.clear();
        var now = compile(rq, read(rq, true), release);
        var bad = List.copyOf(errors); errors.clear();
        int i = 0; for (var l : List.of(changed, added, removed, warnings)) { l.clear(); l.addAll(keep.get(i++)); }
        if (!bad.isEmpty()) { doubts.add("the restored code of the changed files does not compile by itself (" + bad.get(0) + "), so it could not be compared with the original: check the changed methods against the byte code"); return; }
        for (var w : want.entrySet()) {
            if (!now.containsKey(w.getKey()) || !orig.containsKey(w.getKey())) continue;
            for (var x : ClassFile.of().parse(now.get(w.getKey())).methods()) {
                if (!w.getValue().methods.contains(pkey(x))) continue;
                for (var y : ClassFile.of().parse(orig.get(w.getKey())).methods()) if (y.methodName().equals(x.methodName()) && y.methodType().equalsString(x.methodType().stringValue())) {
                    var a = facts(orig, w.getKey(), y); var b = facts(now, w.getKey(), x);
                    var lost = less(a, b); var extra = less(b, a);
                    if (!lost.isEmpty() || !extra.isEmpty()) doubts.add(w.getKey().replace('/', '.') + "." + pkey(x) + ": the decompiler did not restore it exactly." + (lost.isEmpty() ? "" : " Only in the original: " + lost.stream().limit(8).collect(Collectors.joining("; ")) + ".") + (extra.isEmpty() ? "" : " Only in the restored code: " + extra.stream().limit(8).collect(Collectors.joining("; ")) + "."));
                }
            }
        }
    }
    static List<String> less(Map<String, Integer> a, Map<String, Integer> b) { return a.entrySet().stream().filter(e -> e.getValue() > b.getOrDefault(e.getKey(), 0)).map(Map.Entry::getKey).toList(); }
    static Map<String, Integer> facts(Map<String, byte[]> in, String cls, MethodModel m) {
        var r = new TreeMap<String, Integer>(); var seen = new HashSet<String>(); var todo = new ArrayDeque<Object[]>(); todo.add(new Object[]{cls, m});
        while (!todo.isEmpty()) {
            var t = todo.poll(); var x = (MethodModel) t[1];
            if (!seen.add(t[0] + "." + x.methodName() + x.methodType()) || x.code().isEmpty()) continue;
            for (var e : x.code().get()) {
                var refs = new HashSet<String[]>(); uses(e, refs);
                for (var q : refs) {
                    var b = in.get(q[0]); if (b == null) continue;
                    boolean anon = compilers(q[0], in) && !q[0].endsWith("$1") || compilers(q[0], in) && e instanceof NewObjectInstruction;
                    for (var y : ClassFile.of().parse(b).methods()) if (anon && e instanceof NewObjectInstruction || q[1] != null && y.methodName().equalsString(q[1]) && y.methodType().equalsString(q[2]) && y.flags().has(java.lang.reflect.AccessFlag.SYNTHETIC)) todo.add(new Object[]{q[0], y});
                }
                String s = switch (e) {
                    case InvokeInstruction i -> i.name().stringValue().startsWith("access$") || compilers(i.owner().asInternalName(), in) || i.name().equalsString("requireNonNull") || i.name().equalsString("getClass") ? null : simple(i.owner().asSymbol()) + "." + i.name() + i.typeSymbol().parameterList().stream().map(ClassDesc::displayName).toList();
                    case FieldInstruction i -> compilers(i.owner().asInternalName(), in) || i.name().stringValue().contains("$") ? null : simple(i.owner().asSymbol()) + "." + i.name();
                    case ConstantInstruction i -> i.constantValue() instanceof String v ? '"' + v + '"' : i.constantValue() instanceof Double || i.constantValue() instanceof Float || i.constantValue() instanceof Long ? "" + i.constantValue() : null;
                    case InvokeDynamicInstruction i -> i.name().stringValue().startsWith("makeConcat") ? "text joined of " + i.typeSymbol().parameterList().stream().map(ClassDesc::displayName).toList() : "lambda " + i.name();
                    default -> null;
                };
                if (s != null) r.merge(s, 1, Integer::sum);
            }
        }
        return r;
    }

    static boolean compilers(String cls, Map<String, byte[]> fresh) { // A$1, A$1Local: anonymous and local classes, switch tables
        int i = cls.lastIndexOf('$'); return i > 0 && i + 1 < cls.length() && Character.isDigit(cls.charAt(i + 1)) || i > 0 && compilers(cls.substring(0, i), fresh);
    }

    static void merge(Req rq, Map<String, byte[]> fresh) throws IOException {
        var cf = ClassFile.of(ClassFile.StackMapsOption.STACK_MAPS_WHEN_REQUIRED, ClassFile.ConstantPoolSharingOption.NEW_POOL, ClassFile.DebugElementsOption.PASS_DEBUG);
        var models = new HashMap<String, ClassModel>();
        for (var e : fresh.entrySet()) models.put(e.getKey(), cf.parse(e.getValue()));
        for (var n : models.keySet().stream().sorted().toList()) if (compilers(n, fresh)) {
            int i = n.lastIndexOf('$'); var up = n.substring(0, i); up = renamed.getOrDefault(up, up); int k = 1; String to;
            do to = up + "$im" + k++ + n.substring(i + 1).replaceAll("^\\d+", ""); while (orig.containsKey(to) || renamed.containsValue(to));
            renamed.put(n, to);
        }
        // which compiled methods are taken: the wanted ones, then everything they use that the compiler has made
        var take = new LinkedHashMap<String, Set<MethodModel>>(); var todo = new ArrayDeque<Object[]>(); var whole = new LinkedHashSet<String>();
        for (var w : want.entrySet()) {
            var m = models.get(w.getKey());
            if (m == null) throw new Stop("class " + w.getKey() + " was not compiled");
            if (w.getValue().whole) { whole.add(w.getKey()); for (var x : m.methods()) todo.add(new Object[]{w.getKey(), x}); continue; }
            var left = new HashSet<>(w.getValue().methods);
            for (var x : m.methods()) {
                var name = x.methodName().stringValue();
                boolean on = left.remove(pkey(x)) || w.getValue().sinit && name.equals("<clinit>") || w.getValue().init && name.equals("<init>") && w.getValue().methods.isEmpty();
                if (on) todo.add(new Object[]{w.getKey(), x});
            }
            // the constructor of an inner class or an enum has hidden parameters in front
            for (var k : List.copyOf(left)) for (var x : m.methods()) if (pkey(x).startsWith(k.substring(0, k.indexOf('('))+ "(") && pkey(x).endsWith((k.contains("()") ? "" : ",") + k.substring(k.indexOf('(') + 1)) && x.methodName().stringValue().equals("<init>") && left.remove(k)) todo.add(new Object[]{w.getKey(), x});
            if (!left.isEmpty()) throw new Stop(w.getKey().replace('/', '.') + ": the compiled form of " + left + " was not found");
        }
        while (!todo.isEmpty()) {
            var t = todo.poll(); var cls = (String) t[0]; var m = (MethodModel) t[1];
            if (!take.computeIfAbsent(cls, k -> new LinkedHashSet<>()).add(m)) continue;
            var refs = new HashSet<String[]>();
            m.code().ifPresent(c -> c.forEach(e -> uses(e, refs)));
            for (var r : refs) {
                var o = models.get(r[0]); if (o == null) continue;
                if (renamed.containsKey(r[0])) { if (whole.add(r[0])) for (var x : o.methods()) todo.add(new Object[]{r[0], x}); continue; }
                if (r[1] == null || whole.contains(r[0])) continue;
                for (var x : o.methods()) if (x.methodName().equalsString(r[1]) && x.methodType().equalsString(r[2]) && x.flags().has(java.lang.reflect.AccessFlag.SYNTHETIC) && !x.flags().has(java.lang.reflect.AccessFlag.BRIDGE)) { synth.putIfAbsent(r[0] + "." + r[1] + r[2], "im$" + r[1] + "$" + synth.size()); todo.add(new Object[]{r[0], x}); }
            }
        }
        Files.createDirectories(rq.out);
        var done = new HashSet<String>();
        for (var n : new LinkedHashSet<>(Stream.concat(want.keySet().stream(), Stream.concat(take.keySet().stream(), whole.stream())).toList())) {
            var src = models.get(n); var to = renamed.getOrDefault(n, n); byte[] b;
            var mine = take.getOrDefault(n, Set.of());
            var remap = remapper();
            if (whole.contains(n)) b = cf.transformClass(src, desc(to), remap.andThen(ClassTransform.ACCEPT_ALL));
            else {
                var old = cf.parse(orig.get(n)); var w = want.getOrDefault(n, new Want());
                var by = new HashMap<String, MethodModel>();
                for (var x : mine) by.put(x.methodName().stringValue() + x.methodType().stringValue(), x);
                boolean up = old.majorVersion() < src.majorVersion();
                var c2 = up && old.majorVersion() < 50 ? ClassFile.of(ClassFile.StackMapsOption.GENERATE_STACK_MAPS, ClassFile.ClassHierarchyResolverOption.of(hierarchy())) : cf;
                b = c2.build(old.thisClass().asSymbol(), cb -> {
                    var have = new HashSet<String>();
                    for (ClassElement e : old) switch (e) {
                        case ClassFileVersion v -> cb.withVersion(Math.max(old.majorVersion(), src.majorVersion()), old.minorVersion());
                        case MethodModel m -> {
                            var k = m.methodName().stringValue() + m.methodType().stringValue(); have.add(k);
                            var x = by.get(k);
                            if (x == null) cb.with(m); else put(cb, n, x, m, remap);
                        }
                        case FieldModel fm -> {
                            have.add("F" + fm.fieldName().stringValue());
                            var nw = w.fields.contains(fm.fieldName().stringValue()) ? src.fields().stream().filter(y -> y.fieldName().equalsString(fm.fieldName().stringValue())).findFirst().orElse(null) : null;
                            if (nw != null && nw.findAttribute(Attributes.constantValue()).isPresent()) cb.withField(fm.fieldName().stringValue(), fm.fieldTypeSymbol(), fb -> { fb.withFlags(fm.flags().flagsMask()); fm.attributes().forEach(q -> { if (q instanceof FieldElement fe && !(q instanceof ConstantValueAttribute)) fb.with(fe); }); fb.with(ConstantValueAttribute.of(nw.findAttribute(Attributes.constantValue()).get().constant().constantValue())); });
                            else cb.with(fm);
                        }
                        case InnerClassesAttribute ic -> {}
                        case NestMembersAttribute nm -> {}
                        default -> cb.with(e);
                    }
                    for (var x : mine) if (!have.contains(x.methodName().stringValue() + x.methodType().stringValue()) || synth.containsKey(n + "." + x.methodName().stringValue() + x.methodType().stringValue())) { if (!by.containsKey("") ) add(cb, n, x, have, remap); }
                    for (var x : src.fields()) if ((w.fields.contains(x.fieldName().stringValue()) || used(mine, n, x.fieldName().stringValue(), x)) && !have.contains("F" + x.fieldName().stringValue())) cb.transformField(x, FieldTransform.ACCEPT_ALL);
                    // the lists of inner classes and nest members: the old ones and the new ones
                    var inner = new LinkedHashMap<String, InnerClassInfo>();
                    old.findAttribute(Attributes.innerClasses()).ifPresent(q -> q.classes().forEach(i -> inner.put(i.innerClass().asInternalName(), i)));
                    src.findAttribute(Attributes.innerClasses()).ifPresent(q -> q.classes().forEach(i -> { var k = renamed.getOrDefault(i.innerClass().asInternalName(), i.innerClass().asInternalName()); if (whole.contains(i.innerClass().asInternalName()) || !models.containsKey(i.innerClass().asInternalName())) inner.putIfAbsent(k, InnerClassInfo.of(desc(k), i.outerClass().map(o -> desc(renamed.getOrDefault(o.asInternalName(), o.asInternalName()))), i.innerName().map(u -> u.stringValue()), i.flagsMask())); }));
                    if (!inner.isEmpty()) cb.with(InnerClassesAttribute.of(List.copyOf(inner.values())));
                    var nest = new LinkedHashSet<String>();
                    old.findAttribute(Attributes.nestMembers()).ifPresent(q -> q.nestMembers().forEach(i -> nest.add(i.asInternalName())));
                    if (old.findAttribute(Attributes.nestHost()).isEmpty() && src.majorVersion() >= 55) for (var k : whole) if (k.startsWith(n + "$")) nest.add(renamed.getOrDefault(k, k));
                    if (!nest.isEmpty()) cb.with(NestMembersAttribute.of(nest.stream().map(k -> cb.constantPool().classEntry(desc(k))).toList()));
                });
                compare(n, old, cf.parse(b), by.keySet());
            }
            for (var e : ClassFile.of(ClassFile.ClassHierarchyResolverOption.of(hierarchy(fresh))).verify(b)) if (!e.getMessage().contains("Could not resolve")) warnings.add("check: " + to.replace('/', '.') + ": " + e.getMessage().lines().findFirst().orElse(""));
            var p = rq.out.resolve(to + ".class"); Files.createDirectories(p.getParent()); Files.write(p, b); done.add(to);
        }
        for (var e : orig.entrySet()) if (!done.contains(e.getKey())) same += cf.parse(e.getValue()).methods().size();
    }
    static ClassDesc desc(String internal) { return ClassDesc.ofInternalName(internal); }
    static boolean used(Set<MethodModel> ms, String cls, String field, FieldModel f) { // $assertionsDisabled, $VALUES…: made by the compiler for the new code
        return f.flags().has(java.lang.reflect.AccessFlag.SYNTHETIC) && ms.stream().anyMatch(m -> m.code().isPresent() && m.code().get().elementStream().anyMatch(e -> e instanceof FieldInstruction i && i.name().equalsString(field) && i.owner().asInternalName().equals(cls)));
    }
    static void uses(CodeElement e, Set<String[]> to) {
        switch (e) {
            case InvokeInstruction i -> { if (!i.owner().asSymbol().isArray()) to.add(new String[]{i.owner().asInternalName(), i.name().stringValue(), i.type().stringValue()}); }
            case FieldInstruction i -> to.add(new String[]{i.owner().asInternalName(), null, null});
            case NewObjectInstruction i -> to.add(new String[]{i.className().asInternalName(), null, null});
            case TypeCheckInstruction i -> { if (!i.type().asSymbol().isArray()) to.add(new String[]{i.type().asInternalName(), null, null}); }
            case NewReferenceArrayInstruction i -> { if (!i.componentType().asSymbol().isArray()) to.add(new String[]{i.componentType().asInternalName(), null, null}); }
            case ConstantInstruction.LoadConstantInstruction i -> { if (i.constantEntry() instanceof ClassEntry c && !c.asSymbol().isArray()) to.add(new String[]{c.asInternalName(), null, null}); }
            case InvokeDynamicInstruction i -> { for (var a : i.bootstrapArgs()) if (a instanceof DirectMethodHandleDesc h) to.add(new String[]{h.owner().descriptorString().substring(1, h.owner().descriptorString().length() - 1), h.methodName(), h.lookupDescriptor()}); }
            default -> {}
        }
    }

    // ---- names
    static ClassDesc map(ClassDesc d) {
        if (d.isArray()) { int n = 0; while (d.isArray()) { d = d.componentType(); n++; } return map(d).arrayType(n); }
        if (d.isPrimitive()) return d;
        var s = d.descriptorString(); var to = renamed.get(s.substring(1, s.length() - 1)); return to == null ? d : desc(to);
    }
    static MethodTypeDesc map(MethodTypeDesc d) { return MethodTypeDesc.of(map(d.returnType()), d.parameterList().stream().map(JavaPatch::map).toList()); }
    static String name(String owner, String n, String d) { return synth.getOrDefault(owner + "." + n + d, n); }
    static ConstantDesc map(ConstantDesc c) {
        return switch (c) {
            case ClassDesc d -> map(d);
            case MethodTypeDesc d -> map(d);
            case DirectMethodHandleDesc h -> {
                var o = h.owner().descriptorString(); o = o.startsWith("L") ? o.substring(1, o.length() - 1) : o;
                boolean fld = switch (h.kind()) { case GETTER, SETTER, STATIC_GETTER, STATIC_SETTER -> true; default -> false; };
                yield fld ? h : h.kind() == DirectMethodHandleDesc.Kind.CONSTRUCTOR ? MethodHandleDesc.ofConstructor(map(h.owner()), map(MethodTypeDesc.ofDescriptor(h.lookupDescriptor())).parameterArray())
                    : MethodHandleDesc.ofMethod(h.kind(), map(h.owner()), name(o, h.methodName(), h.lookupDescriptor()), map(MethodTypeDesc.ofDescriptor(h.lookupDescriptor())));
            }
            default -> c;
        };
    }
    static CodeTransform code() {
        return (b, e) -> {
            switch (e) {
                case InvokeInstruction i -> { var o = i.owner().asInternalName(); b.invoke(i.opcode(), map(i.owner().asSymbol()), name(o, i.name().stringValue(), i.type().stringValue()), map(i.typeSymbol()), i.isInterface()); }
                case FieldInstruction i -> b.fieldAccess(i.opcode(), map(i.owner().asSymbol()), i.name().stringValue(), map(i.typeSymbol()));
                case NewObjectInstruction i -> b.new_(map(i.className().asSymbol()));
                case TypeCheckInstruction i -> { if (i.opcode() == Opcode.CHECKCAST) b.checkcast(map(i.type().asSymbol())); else b.instanceOf(map(i.type().asSymbol())); }
                case NewReferenceArrayInstruction i -> b.anewarray(map(i.componentType().asSymbol()));
                case NewMultiArrayInstruction i -> b.multianewarray(map(i.arrayType().asSymbol()), i.dimensions());
                case ConstantInstruction.LoadConstantInstruction i -> b.loadConstant(map(i.constantValue()));
                case ExceptionCatch c -> c.catchType().ifPresentOrElse(t -> b.exceptionCatch(c.tryStart(), c.tryEnd(), c.handler(), map(t.asSymbol())), () -> b.exceptionCatchAll(c.tryStart(), c.tryEnd(), c.handler()));
                case InvokeDynamicInstruction i -> b.invokedynamic(DynamicCallSiteDesc.of((DirectMethodHandleDesc) map(i.bootstrapMethod()), i.name().stringValue(), map(i.typeSymbol()), i.bootstrapArgs().stream().map(JavaPatch::map).toArray(ConstantDesc[]::new)));
                case LocalVariable v -> b.localVariable(v.slot(), v.name().stringValue(), map(v.typeSymbol()), v.startScope(), v.endScope());
                case LocalVariableType v -> {}
                case RuntimeVisibleTypeAnnotationsAttribute v -> {}
                case RuntimeInvisibleTypeAnnotationsAttribute v -> {}
                default -> b.with(e);
            }
        };
    }
    static ClassTransform remapper() {
        return (cb, e) -> {
            switch (e) {
                case MethodModel m -> cb.withMethod(m.methodName().stringValue(), map(m.methodTypeSymbol()), m.flags().flagsMask(), mb -> body(mb, m));
                case FieldModel f -> cb.withField(f.fieldName().stringValue(), map(f.fieldTypeSymbol()), fb -> { fb.withFlags(f.flags().flagsMask()); f.attributes().forEach(q -> { if (q instanceof FieldElement fe && !(q instanceof SignatureAttribute)) fb.with(fe); }); });
                case Superclass s -> cb.withSuperclass(map(s.superclassEntry().asSymbol()));
                case Interfaces i -> cb.withInterfaceSymbols(i.interfaces().stream().map(x -> map(x.asSymbol())).toList());
                case InnerClassesAttribute ic -> cb.with(InnerClassesAttribute.of(ic.classes().stream().map(i -> InnerClassInfo.of(map(i.innerClass().asSymbol()), i.outerClass().map(o -> map(o.asSymbol())), i.innerName().map(u -> u.stringValue()), i.flagsMask())).toList()));
                case NestMembersAttribute nm -> cb.with(NestMembersAttribute.of(nm.nestMembers().stream().map(x -> cb.constantPool().classEntry(map(x.asSymbol()))).toList()));
                case NestHostAttribute nh -> cb.with(NestHostAttribute.of(cb.constantPool().classEntry(map(nh.nestHost().asSymbol()))));
                default -> cb.with(e);
            }
        };
    }
    static void body(MethodBuilder mb, MethodModel m) {
        for (MethodElement e : m) switch (e) { case CodeModel c -> mb.transformCode(c, code()); case AccessFlags f -> {} default -> mb.with(e); }
    }
    static void put(ClassBuilder cb, String cls, MethodModel x, MethodModel old, ClassTransform t) { // the new code under the old declaration
        cb.withMethod(old.methodName().stringValue(), old.methodTypeSymbol(), old.flags().flagsMask(), mb -> {
            for (MethodElement e : old) if (!(e instanceof CodeModel) && !(e instanceof AccessFlags)) mb.with(e);
            x.code().ifPresent(c -> mb.transformCode(c, code()));
        });
    }
    static void add(ClassBuilder cb, String cls, MethodModel x, Set<String> have, ClassTransform t) {
        var n = name(cls, x.methodName().stringValue(), x.methodType().stringValue());
        if (n.equals("<clinit>") && have.contains("<clinit>()V")) return;
        cb.withMethod(n, map(x.methodTypeSymbol()), x.flags().flagsMask(), mb -> body(mb, x));
    }

    static ClassHierarchyResolver hierarchy() { return hierarchy(Map.of()); }
    static ClassHierarchyResolver hierarchy(Map<String, byte[]> fresh) {
        var rev = new HashMap<String, String>(); renamed.forEach((a, b) -> rev.put(b, a));
        ClassHierarchyResolver own = ClassHierarchyResolver.ofResourceParsing(d -> { var s = d.descriptorString(); s = s.substring(1, s.length() - 1); var b = orig.getOrDefault(s, fresh.get(rev.getOrDefault(s, s))); return b == null ? null : new ByteArrayInputStream(b); });
        return own.orElse(ClassHierarchyResolver.defaultResolver());
    }

    static String text(MethodModel m) { return m.code().map(c -> c.elementStream().filter(e -> e instanceof Instruction).map(JavaPatch::ins).collect(Collectors.joining("\n"))).orElse(""); }
    static String ins(CodeElement e) {
        return switch (e) {
            case BranchInstruction i -> i.opcode().toString().replace("_W", "");
            case LookupSwitchInstruction i -> "LOOKUP" + i.cases().stream().map(c -> "" + c.caseValue()).toList();
            case TableSwitchInstruction i -> "TABLE" + i.lowValue() + ".." + i.highValue();
            case ConstantInstruction i -> "CONST " + i.constantValue();
            case InvokeDynamicInstruction i -> "DYN " + i.name() + i.type() + i.bootstrapArgs();
            case FieldInstruction i -> i.opcode() + " " + i.owner().asInternalName() + "." + i.name() + i.type();
            case InvokeInstruction i -> i.opcode() + " " + i.owner().asInternalName() + "." + i.name() + i.type();
            default -> e.toString();
        };
    }
    static void compare(String n, ClassModel a, ClassModel b, Set<String> touched) {
        var now = new HashMap<String, MethodModel>(); for (var m : b.methods()) now.put(m.methodName().stringValue() + m.methodType().stringValue(), m);
        for (var m : a.methods()) {
            var k = m.methodName().stringValue() + m.methodType().stringValue();
            if (touched.contains(k)) continue;
            if (!now.containsKey(k)) throw new Stop("lost while writing: " + n + "." + k);
            if (!text(m).equals(text(now.get(k)))) throw new Stop("changed by accident while writing: " + n + "." + k);
            same++;
        }
    }
}
