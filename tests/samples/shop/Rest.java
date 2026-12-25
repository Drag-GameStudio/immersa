package shop;
interface Price { double last(double x); }
enum Kind { SMALL, BIG }
class Item { final String name; final double price; Item(String n,double p){name=n;price=p;} }
abstract class Base { protected final String id; int hits; Base(String id){this.id=id;} public String who(){return "base";} }
class Owner { static Cart last; static String show(Cart c){ return c.who()+"/"+c.hits; } }
