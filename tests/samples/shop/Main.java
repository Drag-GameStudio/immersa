package shop;
public class Main { public static void main(String[] a){ Cart c=new Cart("c1"); c.add(new Item("tea",2.5)).add(new Item("cup",10)).add(new Item("gum",.5));
 System.out.printf(java.util.Locale.ROOT,"total %.2f%n",c.total()); System.out.println(c.names("- ")); System.out.println(Owner.show(Owner.last)); System.out.println("stock "+c.stock("cup")+" "+c.stock("x"));
 System.out.println(c.<String>pick(i->i.name)); System.out.println("secret "+c.secret()); StringBuilder b=new StringBuilder(); c.task(b).run(); System.out.println(b); System.out.println(c.sw("b")+" "+c.born()+" "+c.last(10)+" "+c.tryIt(5)+" "+c.tryIt(0)+" "+c.secret());
 try{ c.add(new Item("z",1)).add(new Item("z",1)); }catch(IllegalStateException e){ System.out.println("err "+e.getMessage()); } } }
