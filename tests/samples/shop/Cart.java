package shop;
import java.util.*; import java.util.function.*; import java.util.stream.*;
public class Cart extends Base implements Price {
  private final List<Item> items = new ArrayList<>(); private static final Map<String,Integer> STOCK = new HashMap<>(); static { STOCK.put("tea",3); STOCK.put("cup",7); }
  private int count = 10; public static final int LIMIT = 4; private String title = "Cart"; private final long born;
  public Cart(String id){ super(id); born = 5; } public Cart(){ this("none"); }
  public Cart add(Item i){ if(items.size()>=LIMIT) throw new IllegalStateException("full"); items.add(i); Owner.last=this; return this; }
  public double total(){ double rate=1.1; return items.stream().filter(i->i.price>1).mapToDouble(i->i.price*rate).sum(); }
  public String names(String pre){ StringBuilder b=new StringBuilder(); for(Item i:items) b.append(pre).append(i.name).append('|'); return b.toString(); }
  @Override public String who(){ return title+":"+id+":"+describe(Kind.BIG); }
  public String describe(Kind k){ switch(k){ case SMALL: return "small"; case BIG: return "big"; default: return "?"; } }
  public int stock(String n){ Integer v=STOCK.get(n); return v==null?-1:v; }
  public <T> T pick(Function<Item,T> f){ return items.isEmpty()?null:f.apply(items.get(0)); }
  private class Inner { int k; Inner(int k){this.k=k;} int peek(){ return count+k; } }
  public int secret(){ return new Inner(3).peek(); }
  public Runnable task(final StringBuilder out){ return new Runnable(){ int n=1; public void run(){ out.append("run").append(n).append(count); } }; }
  public String sw(String s){ switch(s){ case "a": return "1"; case "b": return "2"; default: return "0"; } }
  public long born(){ return born; } public double last(double x){ return x*1.2; }
  public int tryIt(int x){ try { return 10/x; } catch(ArithmeticException e){ return -1; } finally { count++; } }
}
