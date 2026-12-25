// Puts changed C# code back into a compiled .NET assembly.
//
// The whole program is never recompiled: decompiled code rarely compiles as a whole. Instead
//  1. the restored file and the changed file are compared member by member (Diff);
//  2. the changed files are compiled with every UNCHANGED body cut out, against the original assembly in which the edited types point to the new code (RefImage, Compile);
//  3. only the changed and new members are moved into the original assembly (Merger); every other method keeps its instructions, and that is checked (Compare).
// Usage: dotnet NetPatch.dll request.json   ->  writes the assembly and report.json. Built by Immersa with the compiler package at the first use.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.Text;
using Mono.Cecil;
using Mono.Cecil.Cil;

class PatchError : Exception { public PatchError(string m) : base(m) { } }

class Src { public string name { get; set; } public string old { get; set; } public string @new { get; set; } }
class Request { public string original { get; set; } public string output { get; set; } public string report { get; set; } public string[] refs { get; set; } public string[] near { get; set; } public Src[] files { get; set; } }

class Report {
    public List<string> changed { get; set; } = new();
    public List<string> added { get; set; } = new();
    public List<string> removed { get; set; } = new();
    public List<string> warnings { get; set; } = new();
    public List<string> doubts { get; set; } = new(); // the decompiler did not restore a changed method exactly
    public List<string> errors { get; set; } = new();
    public int same { get; set; }
}

static class Program {
    static int Main(string[] a) {
        var rq = JsonSerializer.Deserialize<Request>(File.ReadAllText(a[0]));
        var rep = new Report();
        try { Run(rq, rep); }
        catch (PatchError e) { rep.errors.Add(e.Message); }
        catch (Exception e) { rep.errors.Add("internal: " + e.GetType().Name + ": " + e.Message + " " + string.Join(" < ", (e.StackTrace ?? "").Split('\n').Take(4).Select(x => x.Trim()))); }
        File.WriteAllText(rq.report, JsonSerializer.Serialize(rep));
        return rep.errors.Count == 0 ? 0 : 1;
    }

    static void Run(Request rq, Report rep) {
        var res = new Finder(rq.refs, rq.near.Prepend(Path.GetDirectoryName(Path.GetFullPath(rq.original))));
        var read = new ReaderParameters { AssemblyResolver = res, ReadingMode = ReadingMode.Immediate, InMemory = true };
        var orig = ModuleDefinition.ReadModule(rq.original, read);
        if (orig.Types.SelectMany(Merger.Tree).SelectMany(t => t.Methods).Any(m => m.IsNative && m.RVA != 0)) throw new PatchError("This file mixes .NET with machine code (C++/CLI): it cannot be rebuilt.");
        var diff = new Diff(rep);
        int texts = 0;
        foreach (var f in rq.files.Where(f => f.name.EndsWith(".resx"))) texts += Texts.Put(orig, f, rep);
        rq.files = rq.files.Where(f => !f.name.EndsWith(".resx")).ToArray();
        foreach (var f in rq.files) diff.File(f);
        if (rep.errors.Count > 0) return;
        if (!diff.Any && rep.removed.Count == 0 && texts == 0) rep.warnings.Add("no code was changed");
        if (!diff.Any) { Write(orig, rq.output); Compare(rq, read, null, rep); return; }
        var image = RefImage.Make(ModuleDefinition.ReadModule(rq.original, read), diff.Types);
        var patch = Compile(diff, image, orig, res, rep);
        if (patch == null) return;
        var pm = ModuleDefinition.ReadModule(new MemoryStream(patch), read);
        var mg = new Merger(orig, pm, rep);
        mg.Run();
        if (rep.errors.Count > 0) return;
        Write(orig, rq.output);
        Compare(rq, read, mg, rep);
        Doubt(rq, read, diff, image, res, rep);
    }

    /// The restored text of every changed method is compiled as well and compared with the original: a mistake of the decompiler would otherwise come into the program together with the change.
    static void Doubt(Request rq, ReaderParameters read, Diff diff, byte[] image, Finder res, Report rep) {
        if (diff.Hit.Count == 0) return;
        var orig = ModuleDefinition.ReadModule(rq.original, read);
        var d = new Diff(new Report()) { Force = diff.Hit };
        foreach (var f in rq.files) if (f.old != null) d.File(new Src { name = f.name, old = f.old, @new = f.old });
        var quiet = new Report();
        var bin = Compile(d, image, orig, res, quiet);
        if (bin == null) { rep.doubts.Add("the restored code of the changed files does not compile by itself (" + quiet.errors.FirstOrDefault() + "), so it could not be compared with the original: check the changed methods against the IL code"); return; }
        var pm = ModuleDefinition.ReadModule(new MemoryStream(bin), read);
        foreach (var t in pm.Types.SelectMany(Merger.Tree)) {
            var o = orig.GetType(t.FullName);
            if (o == null) continue;
            foreach (var m in t.Methods.Where(m => m.CustomAttributes.Any(a => a.AttributeType.Name == Diff.M + "Attribute"))) {
                var was = o.Methods.FirstOrDefault(x => x.FullName == m.FullName);
                if (was == null) continue;
                var (a, b) = (Uses(was), Uses(m));
                var lost = Less(a, b); var extra = Less(b, a);
                if (lost.Count + extra.Count > 0) rep.doubts.Add($"{m.FullName}: the decompiler did not restore it exactly." + (lost.Count > 0 ? " Only in the original: " + string.Join("; ", lost.Take(8)) + "." : "") + (extra.Count > 0 ? " Only in the restored code: " + string.Join("; ", extra.Take(8)) + "." : ""));
            }
        }
    }
    static List<string> Less(Dictionary<string, int> a, Dictionary<string, int> b) => a.Where(x => x.Value > b.GetValueOrDefault(x.Key)).Select(x => x.Key).ToList();
    static bool Made(string n) => n.StartsWith('<') && !n.EndsWith("k__BackingField") && !n.EndsWith(">P");
    static Dictionary<string, int> Uses(MethodDefinition m) {
        var r = new Dictionary<string, int>(); var seen = new HashSet<MethodDefinition>(); var todo = new Queue<MethodDefinition>(); todo.Enqueue(m);
        void Add(string s) => r[s] = r.GetValueOrDefault(s) + 1;
        while (todo.Count > 0) {
            var x = todo.Dequeue();
            if (!seen.Add(x) || !x.HasBody) continue;
            foreach (var i in x.Body.Instructions) switch (i.Operand) {
                case string s: Add("\"" + s + "\""); break;
                case double v: Add(v.ToString("R")); break;
                case float v: Add(v.ToString("R")); break;
                case long v: Add(v.ToString()); break;
                case MemberReference q when q is MethodReference or FieldReference:
                    var el = q.DeclaringType.GetElementType();
                    if (Made(q.Name) || Made(el.Name)) {
                        var own = q is FieldReference ? null : (q as MethodReference).Resolve();
                        var host = own?.DeclaringType ?? el as TypeDefinition;
                        if (own != null && own.Module == m.Module) todo.Enqueue(own);
                        if (host != null && host.Module == m.Module && host.Methods.FirstOrDefault(y => y.Name == "MoveNext") is { } mv) todo.Enqueue(mv);
                    }
                    else if (q.DeclaringType.Namespace != "System.Runtime.CompilerServices") Add(q is MethodReference mr ? el.Name + "." + mr.Name + "(" + mr.Parameters.Count + ")" : el.Name + "." + q.Name);
                    break;
                case TypeReference t when Made(t.Name) && t.GetElementType() is TypeDefinition td && td.Methods.FirstOrDefault(y => y.Name == "MoveNext") is { } mv2: todo.Enqueue(mv2); break;
            }
            foreach (var a in x.CustomAttributes.Where(a => a.AttributeType.Name.EndsWith("StateMachineAttribute"))) if ((a.ConstructorArguments[0].Value as TypeReference)?.Resolve()?.Methods.FirstOrDefault(y => y.Name == "MoveNext") is { } mv3) todo.Enqueue(mv3);
        }
        return r;
    }

    static void Write(ModuleDefinition m, string to) {
        m.Attributes = (m.Attributes | ModuleAttributes.ILOnly) & ~(ModuleAttributes)4; // a precompiled (ReadyToRun) copy of the old code must not win over the new code
        m.Mvid = Guid.NewGuid(); // the same for a copy Windows may keep (NGEN)
        m.Write(to);
    }

    static byte[] Compile(Diff diff, byte[] image, ModuleDefinition orig, Finder res, Report rep) {
        var refs = new List<MetadataReference> { MetadataReference.CreateFromImage(image) };
        foreach (var p in res.Closure(orig)) refs.Add(MetadataReference.CreateFromFile(p));
        var opt = new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, optimizationLevel: OptimizationLevel.Release, allowUnsafe: true, metadataImportOptions: MetadataImportOptions.All,
            assemblyIdentityComparer: DesktopAssemblyIdentityComparer.Default, deterministic: true, concurrentBuild: true);
        var parse = Diff.Parse;
        var trees = diff.Sources.Select(s => CSharpSyntaxTree.ParseText(s.text, parse, s.name, Encoding.UTF8)).ToList();
        trees.Add(CSharpSyntaxTree.ParseText("[System.AttributeUsage(System.AttributeTargets.All)]internal sealed class " + Diff.M + "Attribute:System.Attribute{}\n[System.AttributeUsage(System.AttributeTargets.All)]internal sealed class " + Diff.MA + "Attribute:System.Attribute{}\n"
            + "[System.AttributeUsage(System.AttributeTargets.All)]internal sealed class " + Diff.MI + "Attribute:System.Attribute{}\n[System.AttributeUsage(System.AttributeTargets.All)]internal sealed class " + Diff.MS + "Attribute:System.Attribute{}", parse));
        var c = CSharpCompilation.Create(RefImage.Name, trees, refs, opt);
        using var ms = new MemoryStream();
        var r = c.Emit(ms);
        if (r.Success) return ms.ToArray();
        foreach (var d in r.Diagnostics.Where(d => d.Severity == DiagnosticSeverity.Error).Take(40)) {
            var p = d.Location.GetLineSpan();
            rep.errors.Add($"{p.Path}({p.StartLinePosition.Line + 1}): {d.Id}: {d.GetMessage()}");
        }
        return null;
    }

    static string Il(MethodDefinition m) {
        if (!m.HasBody) return "";
        var s = new StringBuilder();
        foreach (var i in m.Body.Instructions) s.Append(i.OpCode.Code).Append(' ').Append(i.Operand switch { Instruction t => m.Body.Instructions.IndexOf(t).ToString(), Instruction[] ts => string.Join(",", ts.Select(t => m.Body.Instructions.IndexOf(t))), VariableDefinition v => "v" + v.Index, null => "", var o => o.ToString() }).Append('\n');
        foreach (var h in m.Body.ExceptionHandlers) s.Append(h.HandlerType).Append(h.CatchType?.FullName).Append(m.Body.Instructions.IndexOf(h.TryStart)).Append(',').Append(m.Body.Instructions.IndexOf(h.HandlerStart)).Append(';');
        foreach (var v in m.Body.Variables) s.Append(v.VariableType.FullName).Append(';');
        return s.ToString();
    }

    // Short branches may become long ones when the file is written; the instruction is the same.
    static string Norm(string il) => il.Replace("_S ", " ");

    static IEnumerable<(TypeDefinition, TypeDefinition)> Pairs(IList<TypeDefinition> a, IList<TypeDefinition> b, Report rep) {
        for (int i = 0; i < a.Count; i++) {
            if (i >= b.Count || a[i].FullName != b[i].FullName) { rep.errors.Add("lost while writing: " + a[i].FullName); yield break; }
            yield return (a[i], b[i]);
            foreach (var x in Pairs(a[i].NestedTypes, b[i].NestedTypes, rep)) yield return x;
        }
    }

    static void Compare(Request rq, ReaderParameters read, Merger mg, Report rep) {
        var a = ModuleDefinition.ReadModule(rq.original, read);
        var b = ModuleDefinition.ReadModule(rq.output, read);
        // by place, not by name: overloads may differ only in what their name does not show; new members are always at the end
        foreach (var (t, u) in Pairs(a.Types, b.Types, rep)) {
            for (int i = 0; i < t.Methods.Count; i++) {
                var m = t.Methods[i];
                if (mg != null && mg.Touched.Contains(Merger.Key(m))) continue;
                var n = i < u.Methods.Count ? u.Methods[i] : null;
                if (n == null || n.FullName != m.FullName) { rep.errors.Add("lost while writing: " + m.FullName); return; }
                if (Norm(Il(m)) != Norm(Il(n))) { rep.errors.Add("changed by accident while writing: " + m.FullName); return; }
                rep.same++;
            }
        }
        if (a.Resources.Count != b.Resources.Count) rep.errors.Add("a resource was lost while writing");
    }
}

/// Texts of windows and messages: they lie in .resources files inside the assembly, restored as .resx.
static class Texts {
    static Dictionary<string, string> Read(string xml, out HashSet<string> other) {
        var r = new Dictionary<string, string>(); other = new HashSet<string>();
        foreach (var d in System.Xml.Linq.XDocument.Parse(xml.TrimStart('\uFEFF')).Root.Elements("data"))
            if (d.Attribute("type") == null && d.Attribute("mimetype") == null) r[(string)d.Attribute("name")] = ((string)d.Element("value") ?? "").Replace("\r\n", "\n");
            else other.Add(d.ToString());
        return r;
    }
    public static int Put(ModuleDefinition m, Src f, Report rep) {
        if (f.old == null) { rep.errors.Add($"{f.name}: a new file of texts cannot be added. Put the new texts into an existing one or into the code."); return 0; }
        Dictionary<string, string> a, b; HashSet<string> ao, bo;
        a = Read(f.old, out ao);
        try { b = Read(f.@new, out bo); }
        catch (System.Xml.XmlException e) { rep.errors.Add($"{f.name}({e.LineNumber}): {e.Message}"); return 0; }
        if (!ao.SetEquals(bo)) { rep.errors.Add($"{f.name}: only texts can be changed here, not pictures and other data"); return 0; }
        var put = b.Where(x => !a.TryGetValue(x.Key, out var v) || v != x.Value).ToDictionary(x => x.Key, x => x.Value);
        foreach (var x in put.Keys) (a.ContainsKey(x) ? rep.changed : rep.added).Add($"text {x}");
        foreach (var x in a.Keys.Except(b.Keys)) rep.removed.Add($"text {x} (it stays in the program: other code may use it)");
        if (put.Count == 0) return 0;
        var path = f.name.Split('/').Skip(2).ToArray(); // changes/<part>/…
        var name = string.Join(".", path)[..^5] + ".resources";
        var res = m.Resources.OfType<EmbeddedResource>().FirstOrDefault(r => r.Name == name) ?? m.Resources.OfType<EmbeddedResource>().Where(r => r.Name.EndsWith("." + path[^1][..^5] + ".resources")).ToList() switch { { Count: 1 } l => l[0], _ => null };
        if (res == null) { rep.errors.Add($"{f.name}: the texts were not found in the program under this name"); return 0; }
        var ms = new MemoryStream();
        using (var rd = new System.Resources.ResourceReader(res.GetResourceStream()))
        using (var w = new System.Resources.ResourceWriter(ms)) {
            foreach (System.Collections.DictionaryEntry e in new Entries(rd)) {
                var k = (string)e.Key;
                if (put.Remove(k, out var v)) { w.AddResource(k, v.Replace("\n", Environment.NewLine == "\n" ? "\r\n" : Environment.NewLine)); continue; }
                rd.GetResourceData(k, out var type, out var data);
                if (type.StartsWith("ResourceTypeCode.")) { if (type is "ResourceTypeCode.Stream") { rd.GetEnumerator(); w.AddResource(k, new MemoryStream(data[4..])); } else w.AddResource(k, Value(rd, k)); }
                else w.AddResourceData(k, type, data);
            }
            foreach (var x in put) w.AddResource(x.Key, x.Value);
            w.Generate();
            var i = m.Resources.IndexOf(res);
            m.Resources[i] = new EmbeddedResource(res.Name, res.Attributes, ms.ToArray());
        }
        return 1;
    }
    static object Value(System.Resources.ResourceReader r, string key) { var e = r.GetEnumerator(); while (e.MoveNext()) if ((string)e.Key == key) return e.Value; return null; }
    /// The names only: a picture must not be opened, just copied.
    class Entries : System.Collections.IEnumerable {
        readonly System.Resources.ResourceReader r; public Entries(System.Resources.ResourceReader x) { r = x; }
        public System.Collections.IEnumerator GetEnumerator() { var e = r.GetEnumerator(); while (e.MoveNext()) yield return new System.Collections.DictionaryEntry(e.Key, null); }
    }
}

/// Finds the assemblies the program refers to: first the framework's reference assemblies, then the program's own folder.
class Finder : BaseAssemblyResolver {
    readonly Dictionary<string, string> frame = new(StringComparer.OrdinalIgnoreCase), near = new(StringComparer.OrdinalIgnoreCase);
    readonly Dictionary<string, AssemblyDefinition> open = new(StringComparer.OrdinalIgnoreCase);
    public Finder(IEnumerable<string> refs, IEnumerable<string> dirs) {
        foreach (var (into, list) in new[] { (frame, refs), (near, dirs) })
            foreach (var d in list.Where(Directory.Exists))
                foreach (var f in Directory.EnumerateFiles(d).Where(f => f.EndsWith(".dll", StringComparison.OrdinalIgnoreCase) || f.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)))
                    into.TryAdd(Path.GetFileNameWithoutExtension(f), f);
    }
    public string Path_(string name) => frame.TryGetValue(name, out var p) || near.TryGetValue(name, out p) ? p : null;
    public override AssemblyDefinition Resolve(AssemblyNameReference n, ReaderParameters p) {
        if (open.TryGetValue(n.Name, out var a)) return a;
        var f = Path_(n.Name) ?? throw new AssemblyResolutionException(n);
        return open[n.Name] = AssemblyDefinition.ReadAssembly(f, new ReaderParameters { AssemblyResolver = this, InMemory = true });
    }
    public IEnumerable<string> Closure(ModuleDefinition m) {
        var seen = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var kv in frame) if (Managed(kv.Value) != null) seen[kv.Key] = kv.Value;
        var todo = new Queue<string>(m.AssemblyReferences.Select(r => r.Name));
        while (todo.Count > 0) {
            var n = todo.Dequeue();
            if (seen.ContainsKey(n) || n.Equals(m.Assembly.Name.Name, StringComparison.OrdinalIgnoreCase) || !near.TryGetValue(n, out var f)) continue;
            var refs = Managed(f);
            if (refs == null) continue;
            seen[n] = f;
            foreach (var r in refs) todo.Enqueue(r);
        }
        return seen.Values;
    }
    static string[] Managed(string f) {
        try { using var m = ModuleDefinition.ReadModule(f); return m.Assembly == null ? null : m.AssemblyReferences.Select(r => r.Name).ToArray(); }
        catch (Exception e) when (e is BadImageFormatException or IOException or ArgumentException) { return null; }
    }
}

/// What was changed. Produces the text to compile: the same lines, with the bodies of unchanged members cut out and marks on the changed ones.
class Diff {
    public const string M = "__ImmersaChanged", MA = "__ImmersaAttributes", MI = "__ImmersaInit", MS = "__ImmersaStaticInit";
    public static readonly CSharpParseOptions Parse = new(LanguageVersion.Preview, DocumentationMode.None);
    public List<(string name, string text)> Sources = new();
    public HashSet<string> Types = new(); // full names of the top-level types that are compiled again
    public bool Any;
    public HashSet<string> Hit = new(), Force; // which members were changed; Force: take exactly these as changed
    readonly Report rep;
    public Diff(Report r) { rep = r; }

    static string Name(SyntaxNode n) {
        var s = "";
        for (; n != null; n = n.Parent) {
            if (n is BaseTypeDeclarationSyntax t) s = t.Identifier.ValueText + ((t as TypeDeclarationSyntax)?.TypeParameterList is { } l ? "`" + l.Parameters.Count : "") + (s == "" ? "" : "/" + s);
            else if (n is DelegateDeclarationSyntax d) s = d.Identifier.ValueText + (d.TypeParameterList is { } l2 ? "`" + l2.Parameters.Count : "") + (s == "" ? "" : "/" + s);
            else if (n is BaseNamespaceDeclarationSyntax ns) s = ns.Name + "." + s;
        }
        return s;
    }
    static string Text(SyntaxNode n) => n == null ? "" : n.NormalizeWhitespace(" ", " ").ToString();
    static string Params(BaseParameterListSyntax p) => p == null ? "" : string.Join(",", p.Parameters.Select(x => (x.Modifiers.Any(m => m.IsKind(SyntaxKind.RefKeyword) || m.IsKind(SyntaxKind.OutKeyword) || m.IsKind(SyntaxKind.InKeyword)) ? "&" : "") + Text(x.Type)));

    static string Key(MemberDeclarationSyntax m) => m switch {
        MethodDeclarationSyntax x => "M " + x.ExplicitInterfaceSpecifier + x.Identifier.ValueText + "`" + (x.TypeParameterList?.Parameters.Count ?? 0) + "(" + Params(x.ParameterList) + ")",
        ConstructorDeclarationSyntax x => (IsStatic(x) ? "S " : "C ") + "(" + Params(x.ParameterList) + ")",
        DestructorDeclarationSyntax => "D",
        OperatorDeclarationSyntax x => "O " + x.CheckedKeyword + x.OperatorToken + "(" + Params(x.ParameterList) + ")",
        ConversionOperatorDeclarationSyntax x => "V " + x.ImplicitOrExplicitKeyword + x.CheckedKeyword + Text(x.Type) + "(" + Params(x.ParameterList) + ")",
        PropertyDeclarationSyntax x => "P " + x.ExplicitInterfaceSpecifier + x.Identifier.ValueText,
        IndexerDeclarationSyntax x => "I " + x.ExplicitInterfaceSpecifier + "(" + Params(x.ParameterList) + ")",
        EventDeclarationSyntax x => "E " + x.ExplicitInterfaceSpecifier + x.Identifier.ValueText,
        EventFieldDeclarationSyntax x => "E " + string.Join(",", x.Declaration.Variables.Select(v => v.Identifier.ValueText)),
        BaseFieldDeclarationSyntax x => "F " + string.Join(",", x.Declaration.Variables.Select(v => v.Identifier.ValueText)),
        _ => "T " + Name(m),
    };
    static bool IsStatic(MemberDeclarationSyntax m) => m.Modifiers.Any(SyntaxKind.StaticKeyword);
    static bool IsConst(MemberDeclarationSyntax m) => m.Modifiers.Any(SyntaxKind.ConstKeyword);
    static string Show(MemberDeclarationSyntax m) => (Name(m.Parent) + "." + Key(m)[2..].Split('`')[0]).Replace(".(", ".ctor(") is var s && m is MethodDeclarationSyntax x ? s + "(" + Params(x.ParameterList) + ")" : s;

    public void File(Src f) {
        var text = f.@new.Replace("\r\n", "\n");
        var tree = CSharpSyntaxTree.ParseText(text, Parse, f.name);
        var bad = tree.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error).Take(10).ToList();
        foreach (var d in bad) rep.errors.Add($"{f.name}({d.Location.GetLineSpan().StartLinePosition.Line + 1}): {d.Id}: {d.GetMessage()}");
        if (bad.Count > 0) return;
        var root = tree.GetCompilationUnitRoot();
        if (root.Members.OfType<GlobalStatementSyntax>().Any()) { rep.errors.Add($"{f.name}: statements outside a class are not supported"); return; }
        var was = new Dictionary<string, MemberDeclarationSyntax>();
        if (f.old != null)
            foreach (var t in Decls(CSharpSyntaxTree.ParseText(f.old.Replace("\r\n", "\n"), Parse).GetRoot())) was[Name(t)] = t;
        var ed = new List<TextChange>();
        // attributes of the whole assembly are already in it
        foreach (var l in root.AttributeLists) Blank(ed, l.Span, text);
        foreach (var t in Decls(root)) {
            Types.Add(Name(t));
            One(t, was, ed, text, f.name);
        }
        foreach (var gone in was.Keys.Except(Decls(root).SelectMany(t => t.DescendantNodesAndSelf().OfType<MemberDeclarationSyntax>().Where(x => x is BaseTypeDeclarationSyntax or DelegateDeclarationSyntax)).Select(Name)))
            rep.removed.Add(gone + " (it stays in the program: other code may use it)");
        Sources.Add((f.name, SourceText.From(text).WithChanges(ed.OrderBy(c => c.Span.Start).ThenBy(c => c.Span.Length)).ToString()));
    }

    static IEnumerable<MemberDeclarationSyntax> Decls(SyntaxNode root) =>
        root.DescendantNodes(n => n is CompilationUnitSyntax or BaseNamespaceDeclarationSyntax).OfType<MemberDeclarationSyntax>().Where(x => x is BaseTypeDeclarationSyntax or DelegateDeclarationSyntax);

    static void Blank(List<TextChange> ed, TextSpan s, string text, string put = "") => ed.Add(new TextChange(s, put + new string('\n', text.AsSpan(s.Start, s.Length).Count('\n'))));
    static void Mark(List<TextChange> ed, int at, string what) => ed.Add(new TextChange(new TextSpan(at, 0), "[" + what + "]"));

    static string Head(MemberDeclarationSyntax t) => t switch {
        TypeDeclarationSyntax x => Mods(x) + x.Keyword + x.Identifier + Text(x.TypeParameterList) + Text(x.ParameterList) + Text(x.BaseList) + string.Join(" ", x.ConstraintClauses.Select(Text)),
        EnumDeclarationSyntax x => Text(x),
        _ => Text(t),
    };
    static string Mods(MemberDeclarationSyntax m, bool body = false) => string.Join(" ", m.Modifiers.Where(k => !(body && (k.IsKind(SyntaxKind.AsyncKeyword) || k.IsKind(SyntaxKind.UnsafeKeyword)))).Select(k => k.ValueText).OrderBy(k => k)) + " ";

    void One(MemberDeclarationSyntax t, Dictionary<string, MemberDeclarationSyntax> was, List<TextChange> ed, string text, string file) {
        void Err(SyntaxNode n, string what) => rep.errors.Add($"{file}({n.GetLocation().GetLineSpan().StartLinePosition.Line + 1}): {what}");
        if (!was.TryGetValue(Name(t), out var o)) {
            Mark(ed, t.SpanStart, M);
            rep.added.Add(Name(t));
            Any = true;
            return;
        }
        if (Head(t) != Head(o)) { Err(t, t is EnumDeclarationSyntax or DelegateDeclarationSyntax ? $"{Name(t)}: an existing enum or delegate cannot be changed, because its values are copied into the code that uses it. Add a new type." : $"{Name(t)}: the first line of a type (its name, base types, parameters) cannot be changed. Add a new type instead."); return; }
        if (t is not TypeDeclarationSyntax type) return;
        var old = new Dictionary<string, MemberDeclarationSyntax>();
        foreach (var m in ((TypeDeclarationSyntax)o).Members) if (m is not (BaseTypeDeclarationSyntax or DelegateDeclarationSyntax)) old[Key(m)] = m; else was[Name(m)] = m;
        var news = type.Members.Where(m => m is not (BaseTypeDeclarationSyntax or DelegateDeclarationSyntax)).ToList();
        var state = news.ToDictionary(m => m, m => Force != null ? (Force.Contains(Name(t) + "|" + Key(m)) ? 1 : 0) : !old.TryGetValue(Key(m), out var p) ? 2 : Text(p) != Text(m) ? 1 : 0);
        foreach (var m in news) if (state[m] == 1) Hit.Add(Name(t) + "|" + Key(m));
        foreach (var k in old.Keys.Except(news.Select(Key))) rep.removed.Add(Show(old[k]) + " (it stays in the program: other code may use it)");
        // values given to fields live in the constructors
        bool Inits(MemberDeclarationSyntax m) => m is FieldDeclarationSyntax f && !IsConst(m) && f.Declaration.Variables.Any(v => v.Initializer != null) || m is PropertyDeclarationSyntax { Initializer: not null } || m is EventFieldDeclarationSyntax ef && ef.Declaration.Variables.Any(v => v.Initializer != null);
        bool isIface = t is InterfaceDeclarationSyntax;
        bool Moved(bool st) => news.Any(m => IsStatic(m) == st && state[m] > 0 && (Inits(m) || old.TryGetValue(Key(m), out var p) && Inits(p)) && !IsConst(m) && !(m is PropertyDeclarationSyntax pp && state[m] == 1 && old[Key(m)] is PropertyDeclarationSyntax po && Text(pp.Initializer) == Text(po.Initializer)));
        bool initI = Moved(false), initS = Moved(true);
        var ctors = news.OfType<ConstructorDeclarationSyntax>().ToList();
        bool CtorNew(ConstructorDeclarationSyntax c) => state[c] > 0 || (IsStatic(c) ? initS : initI && !c.Initializer.IsThis());
        bool keepI = initI || ctors.Any(c => !IsStatic(c) && CtorNew(c)), keepS = initS || ctors.Any(c => IsStatic(c) && CtorNew(c));
        if (initI && !ctors.Any(c => !IsStatic(c))) Mark(ed, t.SpanStart, MI);
        if (initS && !ctors.Any(IsStatic)) Mark(ed, t.SpanStart, MS);
        foreach (var m in type.Members) {
            if (m is BaseTypeDeclarationSyntax or DelegateDeclarationSyntax) { One(m, was, ed, text, file); continue; }
            var st = state[m];
            var p = old.GetValueOrDefault(Key(m));
            if (st == 2 && isIface) { Err(m, $"{Show(m)}: nothing can be added to an existing interface, the types that implement it do not have it."); continue; }
            if (st > 0) { Any = true; (st == 2 ? rep.added : rep.changed).Add(Show(m)); }
            if (st == 1 && p.AttributeLists.ToFullString() != m.AttributeLists.ToFullString() && Attr(p) != Attr(m)) Mark(ed, m.SpanStart, MA);
            if (st == 1 && Shape(p) != Shape(m)) { Err(m, $"{Show(m)}: the type or the words before it (static, virtual, readonly…) cannot be changed, other code is compiled against them. Add a new member instead."); continue; }
            switch (m) {
                case BaseFieldDeclarationSyntax f:
                    if (st == 2 || IsConst(m) && st == 1) Mark(ed, m.SpanStart, M);
                    if (IsConst(m) && st == 1) rep.warnings.Add($"{Show(m)} is a constant: the compiler copied its old value into every method that uses it. Those methods must be changed too.");
                    if (!IsConst(m) && !(IsStatic(m) ? keepS : keepI)) foreach (var v in f.Declaration.Variables) if (v.Initializer != null) Blank(ed, v.Initializer.Span, text);
                    break;
                case ConstructorDeclarationSyntax c:
                    if (CtorNew(c)) { Mark(ed, m.SpanStart, M); if (st == 0) rep.changed.Add(Show(m) + " (gives the fields their values)"); }
                    else Cut(ed, text, m, c.Body, c.ExpressionBody, c.SemicolonToken);
                    break;
                case BaseMethodDeclarationSyntax b:
                    if (st > 0) Mark(ed, m.SpanStart, M); else Cut(ed, text, m, b.Body, b.ExpressionBody, b.SemicolonToken);
                    break;
                case BasePropertyDeclarationSyntax b:
                    var pp = m as PropertyDeclarationSyntax;
                    if (pp?.Initializer != null && !(IsStatic(m) ? keepS : keepI)) Blank(ed, TextSpan.FromBounds(pp.Initializer.SpanStart, pp.SemicolonToken.Span.End), text);
                    var arrow = pp?.ExpressionBody ?? (m as IndexerDeclarationSyntax)?.ExpressionBody;
                    if (st > 0) Mark(ed, m.SpanStart, M);
                    if (arrow != null) {
                        var semi = pp != null ? pp.SemicolonToken : ((IndexerDeclarationSyntax)m).SemicolonToken;
                        if (st > 0) { ed.Add(new TextChange(new TextSpan(arrow.SpanStart, 0), "{[" + M + "]get")); ed.Add(new TextChange(new TextSpan(semi.Span.End, 0), "}")); }
                        else Blank(ed, TextSpan.FromBounds(arrow.SpanStart, semi.Span.End), text, "{get{throw null;}}");
                    }
                    else foreach (var a in b.AccessorList.Accessors) {
                        var oa = (p as BasePropertyDeclarationSyntax)?.AccessorList?.Accessors.FirstOrDefault(x => x.Keyword.IsKind(a.Keyword.Kind()));
                        var id = Name(t) + "|" + Key(m) + "|" + a.Keyword;
                        if (st == 2 || st == 1 && (Force != null ? Force.Contains(id) : oa == null || Text(oa) != Text(a))) { Hit.Add(id); Mark(ed, a.SpanStart, M); }
                        else Cut(ed, text, null, a.Body, a.ExpressionBody, a.SemicolonToken);
                    }
                    break;
            }
        }
    }

    static string Attr(MemberDeclarationSyntax m) => string.Join(" ", m.AttributeLists.Select(Text));
    static string Shape(MemberDeclarationSyntax m) => Mods(m, true) + m switch {
        MethodDeclarationSyntax x => Text(x.ReturnType),
        BasePropertyDeclarationSyntax x => Text(x.Type) + string.Join(" ", x.AccessorList?.Accessors.Select(a => a.Keyword.ValueText + a.Modifiers) ?? new[] { "get" }),
        BaseFieldDeclarationSyntax x => Text(x.Declaration.Type),
        _ => "",
    };

    // The declaration stays, the code goes: a mistake of the decompiler in some other method does not stop the build.
    static void Cut(List<TextChange> ed, string text, MemberDeclarationSyntax m, BlockSyntax body, ArrowExpressionClauseSyntax arrow, SyntaxToken semi) {
        if (m != null) foreach (var k in m.Modifiers) if (k.IsKind(SyntaxKind.AsyncKeyword)) ed.Add(new TextChange(k.Span, ""));
        if (body != null) Blank(ed, body.Span, text, "{throw null;}");
        else if (arrow != null) Blank(ed, TextSpan.FromBounds(arrow.SpanStart, semi.Span.End), text, "{throw null;}");
    }
}

static class Ext { public static bool IsThis(this ConstructorInitializerSyntax i) => i != null && i.IsKind(SyntaxKind.ThisConstructorInitializer); }

/// The original assembly as the compiler shall see it: no code, and every use of an edited type leads to the new code ("immersa_patch").
/// Without this `this` inside an edited class would be another type than the same class in the signatures of the rest of the program.
static class RefImage {
    public const string Name = "immersa_patch";
    public static byte[] Make(ModuleDefinition m, HashSet<string> edited) {
        var to = new AssemblyNameReference(Name, new Version(0, 0, 0, 0));
        m.AssemblyReferences.Add(to);
        var gone = m.Types.Where(t => edited.Contains(t.FullName)).ToHashSet();
        var made = new Dictionary<TypeDefinition, TypeReference>();
        TypeReference Ref(TypeDefinition d) {
            if (made.TryGetValue(d, out var r)) return r;
            r = new TypeReference(d.IsNested ? "" : d.Namespace, d.Name, m, d.IsNested ? null : to, d.IsValueType);
            made[d] = r;
            if (d.IsNested) r.DeclaringType = Ref(d.DeclaringType);
            foreach (var g in d.GenericParameters) r.GenericParameters.Add(new GenericParameter(g.Name, r));
            return r;
        }
        bool Gone(TypeDefinition d) { while (d.IsNested) d = d.DeclaringType; return gone.Contains(d); }
        TypeReference T(TypeReference t) {
            switch (t) {
                case null: return null;
                case TypeDefinition d: return Gone(d) ? Ref(d) : d;
                case GenericParameter g: return g;
                case GenericInstanceType g: { var n = new GenericInstanceType(T(g.ElementType)); foreach (var a in g.GenericArguments) n.GenericArguments.Add(T(a)); return n; }
                case ByReferenceType x: return new ByReferenceType(T(x.ElementType));
                case PointerType x: return new PointerType(T(x.ElementType));
                case ArrayType x: { var n = new ArrayType(T(x.ElementType), x.Rank); if (!x.IsVector) for (int i = 0; i < x.Rank; i++) n.Dimensions[i] = x.Dimensions[i]; return n; }
                case RequiredModifierType x: return new RequiredModifierType(T(x.ModifierType), T(x.ElementType));
                case OptionalModifierType x: return new OptionalModifierType(T(x.ModifierType), T(x.ElementType));
                case FunctionPointerType x: x.ReturnType = T(x.ReturnType); foreach (var p in x.Parameters) p.ParameterType = T(p.ParameterType); return x;
                default: return t;
            }
        }
        void Attrs(ICustomAttributeProvider p) {
            if (!p.HasCustomAttributes) return;
            for (int i = p.CustomAttributes.Count - 1; i >= 0; i--) {
                var n = p.CustomAttributes[i].AttributeType;
                bool keep = n.Namespace == "System.Runtime.CompilerServices" && n is not TypeDefinition || n.FullName is "System.ParamArrayAttribute" or "System.Reflection.DefaultMemberAttribute" or "System.FlagsAttribute" or "System.AttributeUsageAttribute";
                if (!keep || p.CustomAttributes[i].ConstructorArguments.Any(a => a.Value is TypeReference)) p.CustomAttributes.RemoveAt(i);
            }
        }
        void Gen(IGenericParameterProvider p) { foreach (var g in p.GenericParameters) { Attrs(g); foreach (var c in g.Constraints) { c.ConstraintType = T(c.ConstraintType); Attrs(c); } } }
        foreach (var t in m.Types.Where(t => !gone.Contains(t)).SelectMany(Merger.Tree)) {
            t.BaseType = T(t.BaseType); Attrs(t); Gen(t);
            foreach (var i in t.Interfaces) { i.InterfaceType = T(i.InterfaceType); Attrs(i); }
            foreach (var f in t.Fields) { f.FieldType = T(f.FieldType); Attrs(f); if (f.InitialValue.Length > 0) f.InitialValue = Array.Empty<byte>(); }
            foreach (var p in t.Properties) { p.PropertyType = T(p.PropertyType); Attrs(p); }
            foreach (var e in t.Events) { e.EventType = T(e.EventType); Attrs(e); }
            foreach (var x in t.Methods) {
                x.ReturnType = T(x.ReturnType); Attrs(x); Attrs(x.MethodReturnType); Gen(x);
                foreach (var p in x.Parameters) { p.ParameterType = T(p.ParameterType); Attrs(p); }
                for (int i = x.Overrides.Count - 1; i >= 0; i--) {
                    var o = x.Overrides[i];
                    var td = o.DeclaringType.GetElementType() as TypeDefinition;
                    if (td == null && o.DeclaringType is not GenericInstanceType) continue;
                    var n = new MethodReference(o.Name, T(o.ReturnType), T(o.DeclaringType)) { HasThis = o.HasThis, ExplicitThis = o.ExplicitThis, CallingConvention = o.CallingConvention };
                    foreach (var g in o.GenericParameters) n.GenericParameters.Add(new GenericParameter(g.Name, n));
                    foreach (var p in o.Parameters) n.Parameters.Add(new ParameterDefinition(T(p.ParameterType)));
                    x.Overrides[i] = td != null && !Gone(td) && o is MethodDefinition ? o : n;
                }
                if (x.HasBody) { x.Body = new Mono.Cecil.Cil.MethodBody(x); var il = x.Body.GetILProcessor(); il.Emit(OpCodes.Ldnull); il.Emit(OpCodes.Throw); }
                x.SecurityDeclarations.Clear();
            }
            t.SecurityDeclarations.Clear();
        }
        foreach (var t in gone) { m.Types.Remove(t); foreach (var x in Merger.Tree(t).Where(x => !x.IsNested)) m.ExportedTypes.Add(new ExportedType(x.Namespace, x.Name, m, to) { Attributes = (TypeAttributes)0x200000 }); }
        m.EntryPoint = null; m.Resources.Clear(); m.CustomAttributes.Clear(); m.Kind = ModuleKind.Dll;
        m.Assembly.CustomAttributes.Clear(); m.Assembly.SecurityDeclarations.Clear();
        // the edited code belongs to this assembly: it may use everything internal
        var ivt = new MethodReference(".ctor", m.TypeSystem.Void, new TypeReference("System.Runtime.CompilerServices", "InternalsVisibleToAttribute", m, m.TypeSystem.CoreLibrary)) { HasThis = true };
        ivt.Parameters.Add(new ParameterDefinition(m.TypeSystem.String));
        var ca = new CustomAttribute(ivt); ca.ConstructorArguments.Add(new CustomAttributeArgument(m.TypeSystem.String, Name));
        m.Assembly.CustomAttributes.Add(ca);
        m.Attributes = (m.Attributes | ModuleAttributes.ILOnly) & ~(ModuleAttributes)4;
        var ms = new MemoryStream(); m.Write(ms); return ms.ToArray();
    }
}

/// Moves the changed members of the freshly compiled code into the original assembly.
class Merger {
    readonly ModuleDefinition o, p;
    readonly Report rep;
    readonly Dictionary<TypeDefinition, TypeDefinition> types = new();
    readonly Dictionary<MethodDefinition, MethodDefinition> methods = new();
    readonly Dictionary<FieldDefinition, FieldDefinition> fields = new();
    readonly Queue<(MethodDefinition from, MethodDefinition to)> bodies = new();
    readonly HashSet<MethodDefinition> filled = new();
    readonly TypeReference tv; readonly MethodReference mv; // carriers of generic parameters: only their position is written
    public readonly HashSet<string> Touched = new();
    int n;
    public static string Key(MethodDefinition m) => m.DeclaringType.FullName + "#" + m.DeclaringType.Methods.IndexOf(m);

    public Merger(ModuleDefinition original, ModuleDefinition patch, Report r) { o = original; p = patch; rep = r; tv = new TypeReference("", "g", o, o); mv = new MethodReference("g", o.TypeSystem.Void, tv); }
    public static IEnumerable<TypeDefinition> Tree(TypeDefinition t) => t.NestedTypes.SelectMany(Tree).Prepend(t);
    static bool Has(ICustomAttributeProvider x, string a) => x.HasCustomAttributes && x.CustomAttributes.Any(c => c.AttributeType.Name == a + "Attribute");
    static bool Made(string name) => name.StartsWith('<') || name.Contains(">g__") || name.Contains(">b__") || name.StartsWith("__StaticArrayInitTypeSize");
    bool IsNew(TypeDefinition t) => Has(t, Diff.M) || t.IsNested && IsNew(t.DeclaringType);

    public void Run() {
        foreach (var t in p.Types.SelectMany(Tree).ToList()) {
            if (Made(t.Name) || t.IsNested && Made(t.DeclaringType.Name) || t.Name.StartsWith("__Immersa") || t.Name == "<Module>") continue;
            if (IsNew(t)) { if (!t.IsNested || !IsNew(t.DeclaringType)) Type(t); continue; }
            var to = o.GetType(t.FullName);
            if (to == null) { if (t.Namespace is "Microsoft.CodeAnalysis" or "System.Runtime.CompilerServices") continue; throw new PatchError($"{t.FullName} is not in the program under this name (the decompiler renamed it), so it cannot be put back."); }
            types[t] = to;
        }
        foreach (var (t, to) in types.ToList()) {
            if (IsNew(t)) continue;
            foreach (var f in t.Fields.Where(f => Has(f, Diff.M))) Field(f);
            foreach (var m in t.Methods.ToList()) {
                bool on = Has(m, Diff.M) || m.IsConstructor && !m.IsStatic && Has(t, Diff.MI) || m.IsConstructor && m.IsStatic && Has(t, Diff.MS);
                if (on) Put(m);
                if (Has(m, Diff.MA)) Attributes(m, Method(m), true);
            }
            foreach (var x in t.Properties.Where(x => Has(x, Diff.M))) {
                foreach (var m in new[] { x.GetMethod, x.SetMethod }) if (m != null && Find(to, m) == null) Put(m);
                if (to.Properties.Any(y => y.Name == x.Name && y.Parameters.Count == x.Parameters.Count && y.Parameters.Zip(x.Parameters).All(z => Sig(z.First.ParameterType) == Sig(Map(z.Second.ParameterType))))) continue;
                to.Properties.Add(Property(x));
            }
            foreach (var x in t.Events.Where(x => Has(x, Diff.M))) if (!to.Events.Any(y => y.Name == x.Name)) { Put(x.AddMethod); Put(x.RemoveMethod); to.Events.Add(Event(x)); }
        }
        while (bodies.Count > 0) { var (a, b) = bodies.Dequeue(); Body(a, b); }
    }

    PropertyDefinition Property(PropertyDefinition x) {
        var q = new PropertyDefinition(x.Name, x.Attributes, Map(x.PropertyType)) { HasThis = x.HasThis };
        if (x.GetMethod != null) q.GetMethod = Method(x.GetMethod);
        if (x.SetMethod != null) q.SetMethod = Method(x.SetMethod);
        Attributes(x, q, false);
        return q;
    }
    EventDefinition Event(EventDefinition x) => new(x.Name, x.Attributes, Map(x.EventType)) { AddMethod = Method(x.AddMethod), RemoveMethod = Method(x.RemoveMethod) };

    void Put(MethodDefinition m) {
        var to = Method(m);
        if (!filled.Add(to)) return;
        Touched.Add(Key(to));
        for (int i = to.CustomAttributes.Count - 1; i >= 0; i--) if (to.CustomAttributes[i].AttributeType.Name is "AsyncStateMachineAttribute" or "IteratorStateMachineAttribute" or "AsyncIteratorStateMachineAttribute") to.CustomAttributes.RemoveAt(i);
        foreach (var a in m.CustomAttributes.Where(a => a.AttributeType.Name is "AsyncStateMachineAttribute" or "IteratorStateMachineAttribute" or "AsyncIteratorStateMachineAttribute")) to.CustomAttributes.Add(Attribute(a));
        bodies.Enqueue((m, to));
    }

    static string Sig(TypeReference t) => t switch {
        GenericParameter g => (g.Type == GenericParameterType.Method ? "!!" : "!") + g.Position,
        GenericInstanceType g => Sig(g.ElementType) + "<" + string.Join(",", g.GenericArguments.Select(Sig)) + ">",
        ArrayType a => Sig(a.ElementType) + "[" + a.Rank + "]", ByReferenceType b => Sig(b.ElementType) + "&", PointerType q => Sig(q.ElementType) + "*",
        IModifierType q => Sig(q.ElementType), FunctionPointerType => "fnptr", _ => t.FullName,
    };
    MethodDefinition Find(TypeDefinition t, MethodReference m) {
        var want = m.Parameters.Select(x => Sig(Map(x.ParameterType))).ToList();
        return t.Methods.FirstOrDefault(x => x.Name == m.Name && x.HasThis == m.HasThis && x.GenericParameters.Count == Math.Max(m.GenericParameters.Count, 0) && x.Parameters.Select(y => Sig(y.ParameterType)).SequenceEqual(want) && (!x.Name.StartsWith("op_") || Sig(x.ReturnType) == Sig(Map(m.ReturnType))));
    }

    // ---- types
    static AssemblyNameReference Asm(TypeReference t) { while (t.DeclaringType != null) t = t.DeclaringType; return t.Scope as AssemblyNameReference; }
    AssemblyNameReference Scope(AssemblyNameReference a) {
        var had = o.AssemblyReferences.FirstOrDefault(x => x.Name == a.Name);
        if (had != null) return had;
        had = new AssemblyNameReference(a.Name, a.Version) { PublicKeyToken = a.PublicKeyToken, Culture = a.Culture };
        o.AssemblyReferences.Add(had);
        return had;
    }
    readonly Dictionary<string, TypeReference> outer = new();
    TypeReference Basic(string n) => n switch {
        "Void" => o.TypeSystem.Void, "Object" => o.TypeSystem.Object, "String" => o.TypeSystem.String, "Boolean" => o.TypeSystem.Boolean, "Char" => o.TypeSystem.Char, "SByte" => o.TypeSystem.SByte, "Byte" => o.TypeSystem.Byte,
        "Int16" => o.TypeSystem.Int16, "UInt16" => o.TypeSystem.UInt16, "Int32" => o.TypeSystem.Int32, "UInt32" => o.TypeSystem.UInt32, "Int64" => o.TypeSystem.Int64, "UInt64" => o.TypeSystem.UInt64,
        "Single" => o.TypeSystem.Single, "Double" => o.TypeSystem.Double, "IntPtr" => o.TypeSystem.IntPtr, "UIntPtr" => o.TypeSystem.UIntPtr, "TypedReference" => o.TypeSystem.TypedReference, _ => null,
    };
    public TypeReference Map(TypeReference t) {
        switch (t) {
            case null: return null;
            case GenericParameter g: {
                IGenericParameterProvider c = g.Type == GenericParameterType.Method ? mv : tv;
                while (c.GenericParameters.Count <= g.Position) c.GenericParameters.Add(new GenericParameter(c));
                return c.GenericParameters[g.Position];
            }
            case GenericInstanceType g: { var x = new GenericInstanceType(Map(g.ElementType)); foreach (var a in g.GenericArguments) x.GenericArguments.Add(Map(a)); return x; }
            case ByReferenceType x: return new ByReferenceType(Map(x.ElementType));
            case PointerType x: return new PointerType(Map(x.ElementType));
            case PinnedType x: return new PinnedType(Map(x.ElementType));
            case SentinelType x: return new SentinelType(Map(x.ElementType));
            case ArrayType x: { var y = new ArrayType(Map(x.ElementType), x.Rank); if (!x.IsVector) for (int i = 0; i < x.Rank; i++) y.Dimensions[i] = x.Dimensions[i]; return y; }
            case RequiredModifierType x: return new RequiredModifierType(Map(x.ModifierType), Map(x.ElementType));
            case OptionalModifierType x: return new OptionalModifierType(Map(x.ModifierType), Map(x.ElementType));
            case FunctionPointerType x: { var y = new FunctionPointerType { HasThis = x.HasThis, ExplicitThis = x.ExplicitThis, CallingConvention = x.CallingConvention, ReturnType = Map(x.ReturnType) }; foreach (var a in x.Parameters) y.Parameters.Add(new ParameterDefinition(Map(a.ParameterType))); return y; }
            case TypeDefinition d: return Type(d);
        }
        var asm = Asm(t);
        if (asm == null) return Type(t.Resolve());
        if (asm.Name == o.Assembly.Name.Name || asm.Name == RefImage.Name) return o.GetType(t.FullName) ?? throw new PatchError($"type {t.FullName} was not found in the program");
        if (t.Namespace == "System" && t.DeclaringType == null && Basic(t.Name) is { } basic) return basic; // int, string… have codes of their own in signatures
        var key = asm.Name + ":" + t.FullName;
        if (outer.TryGetValue(key, out var r)) return r;
        bool val = t.IsValueType || Struct(t); // a reference alone does not always know it, and the signature must say it right
        r = t.DeclaringType != null ? new TypeReference("", t.Name, o, null, val) { DeclaringType = Map(t.DeclaringType) } : new TypeReference(t.Namespace, t.Name, o, Scope(asm), val);
        foreach (var _ in t.GenericParameters) r.GenericParameters.Add(new GenericParameter(r));
        return outer[key] = r;
    }

    static bool Struct(TypeReference t) { try { return t.Resolve()?.IsValueType ?? false; } catch (AssemblyResolutionException) { return false; } }

    TypeDefinition Type(TypeDefinition t) {
        if (types.TryGetValue(t, out var to)) return to;
        bool pid = t.Name == "<PrivateImplementationDetails>" || t.IsNested && t.DeclaringType.Name == "<PrivateImplementationDetails>";
        if (!Made(t.Name) && !IsNew(t) && !pid && !(t.IsNested && Made(t.DeclaringType.Name))) throw new PatchError($"type {t.FullName} was not found in the program");
        var host = t.IsNested ? Type(t.DeclaringType) : null;
        var name = Made(t.Name) ? t.Name + "_im" + ++n : t.Name;
        to = new TypeDefinition(t.Namespace, name, t.Attributes) { PackingSize = t.PackingSize, ClassSize = t.ClassSize };
        types[t] = to;
        if (host != null) host.NestedTypes.Add(to);
        else { if (o.GetType(to.FullName) != null) throw new PatchError($"there is already a type {to.FullName} in the program"); o.Types.Add(to); }
        Generic(t, to);
        to.BaseType = Map(t.BaseType);
        foreach (var i in t.Interfaces) to.Interfaces.Add(new InterfaceImplementation(Map(i.InterfaceType)));
        Attributes(t, to, false);
        if (pid) return to; // only what is used is taken from here
        foreach (var x in t.NestedTypes) Type(x);
        foreach (var f in t.Fields) Field(f);
        foreach (var m in t.Methods) Put(m);
        foreach (var x in t.Properties) to.Properties.Add(Property(x));
        foreach (var x in t.Events) to.Events.Add(Event(x));
        return to;
    }

    void Generic(IGenericParameterProvider a, IGenericParameterProvider b) {
        foreach (var g in a.GenericParameters) b.GenericParameters.Add(new GenericParameter(g.Name, b) { Attributes = g.Attributes });
        for (int i = 0; i < a.GenericParameters.Count; i++) foreach (var c in a.GenericParameters[i].Constraints) b.GenericParameters[i].Constraints.Add(new GenericParameterConstraint(Map(c.ConstraintType)));
    }

    // ---- members
    FieldDefinition Field(FieldDefinition f) {
        if (fields.TryGetValue(f, out var to)) return to;
        var t = Type(f.DeclaringType);
        to = t.Fields.FirstOrDefault(x => x.Name == f.Name);
        if (to == null) {
            if (!Has(f, Diff.M) && !IsNew(f.DeclaringType) && !Made(f.Name) && !Made(f.DeclaringType.Name) && !(f.Name.Contains("k__") )) {
                if (!t.Events.Any(e => e.Name == f.Name)) throw new PatchError($"field {f.FullName} was not found in the program");
            }
            to = new FieldDefinition(f.Name, f.Attributes, Map(f.FieldType)) { Offset = f.Offset };
            if (f.HasConstant) to.Constant = f.Constant;
            if (f.InitialValue.Length > 0) to.InitialValue = f.InitialValue;
            Attributes(f, to, false);
            t.Fields.Add(to);
        }
        else if (Has(f, Diff.M) && f.HasConstant) to.Constant = f.Constant;
        return fields[f] = to;
    }

    MethodDefinition Method(MethodDefinition m) {
        if (methods.TryGetValue(m, out var to)) return to;
        var t = Type(m.DeclaringType);
        bool made = Made(m.Name) && !IsNew(m.DeclaringType) && !Made(m.DeclaringType.Name);
        if (!made) to = Find(t, m);
        if (to != null) return methods[m] = to;
        bool auto = m.CustomAttributes.Any(a => a.AttributeType.Name == "CompilerGeneratedAttribute");
        if (!made && !auto && !Has(m, Diff.M) && !IsNew(m.DeclaringType) && !Made(m.DeclaringType.Name) && !m.IsConstructor) throw new PatchError($"method {m.FullName} was not found in the program");
        to = new MethodDefinition(made ? m.Name + "_im" + ++n : m.Name, m.Attributes, o.TypeSystem.Void) { ImplAttributes = m.ImplAttributes, SemanticsAttributes = m.SemanticsAttributes, HasThis = m.HasThis, ExplicitThis = m.ExplicitThis, CallingConvention = m.CallingConvention };
        methods[m] = to;
        t.Methods.Add(to);
        Generic(m, to);
        to.ReturnType = Map(m.ReturnType);
        foreach (var x in m.Parameters) {
            var q = new ParameterDefinition(x.Name, x.Attributes, Map(x.ParameterType));
            if (x.HasConstant) q.Constant = x.Constant;
            Attributes(x, q, false);
            to.Parameters.Add(q);
        }
        foreach (var x in m.Overrides) to.Overrides.Add(Map(x));
        if (m.PInvokeInfo is { } pi) {
            var mod = o.ModuleReferences.FirstOrDefault(x => x.Name == pi.Module.Name);
            if (mod == null) o.ModuleReferences.Add(mod = new ModuleReference(pi.Module.Name));
            to.PInvokeInfo = new PInvokeInfo(pi.Attributes, pi.EntryPoint, mod);
        }
        Attributes(m, to, false);
        Touched.Add(Key(to));
        if (filled.Add(to)) bodies.Enqueue((m, to));
        return to;
    }

    MethodReference Map(MethodReference m) {
        if (m is GenericInstanceMethod g) { var x = new GenericInstanceMethod(Map(g.ElementMethod)); foreach (var a in g.GenericArguments) x.GenericArguments.Add(Map(a)); return x; }
        var name = m.Name;
        if (m.DeclaringType is not ArrayType) {
            var el = m.DeclaringType.GetElementType();
            var asm = el is TypeDefinition ? null : Asm(el);
            if (asm == null) { // the freshly compiled code
                var d = m as MethodDefinition ?? m.Resolve();
                var to = Method(d);
                if (m.DeclaringType is not GenericInstanceType) return to;
                name = to.Name;
            }
            else if (asm.Name == o.Assembly.Name.Name && m.DeclaringType is not GenericInstanceType) {
                var t = (TypeDefinition)Map(el);
                return Find(t, m) ?? throw new PatchError($"method {m.FullName} was not found in the program");
            }
        }
        var r = new MethodReference(name, o.TypeSystem.Void, Map(m.DeclaringType)) { HasThis = m.HasThis, ExplicitThis = m.ExplicitThis, CallingConvention = m.CallingConvention };
        foreach (var _ in m.GenericParameters) r.GenericParameters.Add(new GenericParameter(r));
        r.ReturnType = Map(m.ReturnType);
        foreach (var x in m.Parameters) r.Parameters.Add(new ParameterDefinition(Map(x.ParameterType)));
        return r;
    }

    FieldReference Map(FieldReference f) {
        var el = f.DeclaringType.GetElementType();
        var asm = el is TypeDefinition ? null : Asm(el);
        if (asm == null) {
            var to = Field(f as FieldDefinition ?? f.Resolve());
            return f.DeclaringType is GenericInstanceType ? new FieldReference(to.Name, Map(f.FieldType), Map(f.DeclaringType)) : to;
        }
        if (asm.Name == o.Assembly.Name.Name && f.DeclaringType is not GenericInstanceType)
            return ((TypeDefinition)Map(el)).Fields.FirstOrDefault(x => x.Name == f.Name) ?? throw new PatchError($"field {f.FullName} was not found in the program");
        return new FieldReference(f.Name, Map(f.FieldType), Map(f.DeclaringType));
    }

    // ---- attributes
    CustomAttribute Attribute(CustomAttribute a) {
        var r = new CustomAttribute(Map(a.Constructor));
        CustomAttributeArgument Arg(CustomAttributeArgument x) => new(Map(x.Type), x.Value switch { TypeReference t => Map(t), CustomAttributeArgument i => Arg(i), CustomAttributeArgument[] l => l.Select(Arg).ToArray(), _ => x.Value });
        foreach (var x in a.ConstructorArguments) r.ConstructorArguments.Add(Arg(x));
        foreach (var x in a.Fields) r.Fields.Add(new CustomAttributeNamedArgument(x.Name, Arg(x.Argument)));
        foreach (var x in a.Properties) r.Properties.Add(new CustomAttributeNamedArgument(x.Name, Arg(x.Argument)));
        return r;
    }
    void Attributes(ICustomAttributeProvider a, ICustomAttributeProvider b, bool instead) {
        if (instead) b.CustomAttributes.Clear();
        foreach (var x in a.CustomAttributes) {
            if (x.AttributeType.Name.StartsWith("__Immersa") || x.AttributeType is TypeDefinition d && !IsNew(d) && !types.ContainsKey(d)) continue; // marks, and the compiler's own notes
            b.CustomAttributes.Add(Attribute(x));
        }
    }

    // ---- code
    void Body(MethodDefinition a, MethodDefinition b) {
        if (!a.HasBody) return;
        var x = new Mono.Cecil.Cil.MethodBody(b) { InitLocals = a.Body.InitLocals, MaxStackSize = a.Body.MaxStackSize };
        foreach (var v in a.Body.Variables) x.Variables.Add(new VariableDefinition(Map(v.VariableType)));
        var at = new Dictionary<Instruction, Instruction>();
        var nop = OpCodes.Nop;
        foreach (var i in a.Body.Instructions) { var c = Instruction.Create(nop); c.OpCode = i.OpCode; at[i] = c; x.Instructions.Add(c); }
        foreach (var i in a.Body.Instructions) at[i].Operand = i.Operand switch {
            null => null, Instruction t => at[t], Instruction[] t => t.Select(q => at[q]).ToArray(), VariableDefinition v => x.Variables[v.Index],
            ParameterDefinition q => q.Index < 0 ? x.ThisParameter : b.Parameters[q.Index],
            TypeReference t => Map(t), MethodReference m => Map(m), FieldReference f => Map(f),
            Mono.Cecil.CallSite c => Site(c), var other => other,
        };
        foreach (var h in a.Body.ExceptionHandlers) x.ExceptionHandlers.Add(new ExceptionHandler(h.HandlerType) { CatchType = Map(h.CatchType), TryStart = At(h.TryStart), TryEnd = At(h.TryEnd), HandlerStart = At(h.HandlerStart), HandlerEnd = At(h.HandlerEnd), FilterStart = At(h.FilterStart) });
        Instruction At(Instruction i) => i == null ? null : at[i];
        b.Body = x;
    }
    Mono.Cecil.CallSite Site(Mono.Cecil.CallSite c) { var r = new Mono.Cecil.CallSite(Map(c.ReturnType)) { HasThis = c.HasThis, ExplicitThis = c.ExplicitThis, CallingConvention = c.CallingConvention }; foreach (var q in c.Parameters) r.Parameters.Add(new ParameterDefinition(Map(q.ParameterType))); return r; }
}
