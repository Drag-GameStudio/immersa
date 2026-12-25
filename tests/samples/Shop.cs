// A small program for tests/real_changes.py: it uses everything the compiler turns into something else (lambdas, iterators, async, records, switches over text...)
using System; using System.Collections.Generic; using System.Linq; using System.Threading.Tasks; using System.Text;
[assembly: System.Runtime.Versioning.TargetFramework(".NETCoreApp,Version=v8.0")]
namespace Shop {
  public interface IPrice { decimal Final(decimal x); }
  public enum Kind { Small, Big = 5 }
  public record Item(string Name, decimal Price) { public Kind K { get; init; } = Kind.Small; }
  public struct Money { public decimal V; public Money(decimal v){V=v;} public static Money operator +(Money a, Money b)=>new Money(a.V+b.V); public static implicit operator Money(decimal d)=>new Money(d); public override string ToString()=>V.ToString("0.00"); }
  public static class Ext { public static string Twice(this string s)=>s+s; }
  public abstract class Base { protected readonly string id; internal int hits; protected Base(string id){this.id=id;} public virtual string Who()=>"base "+id; }
  public class Cart : Base, IPrice {
    private readonly List<Item> items = new List<Item>();
    private static readonly Dictionary<string,int> stock = new Dictionary<string,int>{{"tea",3},{"cup",7}};
    private int count = 10; const int Limit = 4;
    public event Action<Cart,string> Added;
    public string Title { get; set; } = "Cart";
    public int Count => items.Count;
    public Item this[int i] => items[i];
    public Cart(string id):base(id){ }
    public Cart Add(Item i){ if(items.Count>=Limit) throw new InvalidOperationException("full"); items.Add(i); Added?.Invoke(this,i.Name); Owner.Last=this; return this; }
    decimal IPrice.Final(decimal x)=>x*1.2m;
    public decimal Total(){ decimal rate=1.1m; return items.Where(i=>i.Price>1).Sum(i=>i.Price*rate); }
    public IEnumerable<string> Names(string pre){ foreach(var i in items) yield return pre+i.Name; }
    public async Task<int> Load(int n){ await Task.Delay(1); int s=0; for(int i=0;i<n;i++) s+=i; await Task.Yield(); return s+count; }
    public override string Who(){ return Title+":"+id+":"+Describe(Kind.Big); }
    public string Describe(Kind k){ switch(k){ case Kind.Small: return "small"; case Kind.Big: return "big"; default: return "?"; } }
    public int Stock(string n){ return stock.TryGetValue(n,out var v)?v:-1; }
    public T Pick<T>(Func<Item,T> f) where T:class { return items.Count>0?f(items[0]):null; }
    private class Inner { public Cart c; public int Peek(){ return c.count; } }
    public int Secret(){ return new Inner{c=this}.Peek(); }
    public string Hash(string s){ switch(s){case "a":return "1";case "b":return "2";case "c":return "3";case "d":return "4";case "e":return "5";case "f":return "6";case "g":return "7";case "h":return "8"; default:return "0";} }
    public unsafe int Raw(){ int* p=stackalloc int[4]; for(int i=0;i<4;i++)p[i]=i; return p[3]; }
  }
  public static class Owner { public static Cart Last; public static string Show(Cart c)=>c.Who()+"/"+c.hits; }
  public class Box<T> where T:notnull { T v; public Box(T v){this.v=v;} public Box<U> To<U>(Func<T,U> f) where U:notnull =>new Box<U>(f(v)); public override string ToString(){return "box("+v+")";} }
  static class Program { static async Task<int> Main(string[] a){
    var log=new StringBuilder(); var c=new Cart("c1"); c.Added+=(x,n)=>log.Append(n).Append(',');
    c.Add(new Item("tea",2.5m)).Add(new Item("cup",10m){K=Kind.Big}).Add(new Item("gum",0.5m));
    Console.WriteLine("log "+log); Console.WriteLine("total "+c.Total().ToString("0.00")); Console.WriteLine(string.Join("|",c.Names("- ")));
    Console.WriteLine("load "+await c.Load(5)); Console.WriteLine(Owner.Show(Owner.Last)); Console.WriteLine("stock "+c.Stock("cup")+" "+c.Stock("x"));
    Console.WriteLine(c.Pick(i=>i.Name)); Console.WriteLine("secret "+c.Secret()+" "+c.Raw()+" "+c.Hash("g")); Console.WriteLine(new Box<int>(4).To(x=>x+"!").ToString());
    Console.WriteLine(((IPrice)c).Final(10)+" "+(new Money(1)+2m)+" "+"ab".Twice()+" "+c[0]+" "+c.Count); try{ c.Add(c[0]).Add(c[0]); }catch(InvalidOperationException e){ Console.WriteLine("err "+e.Message);} return 0; } }
}
