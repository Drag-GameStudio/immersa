from shop.cart import Cart, LIMIT


def greet(name):
    return "hello " + name


def main():
    c = Cart("c1")
    c.add("tea", 2.5).add("cup", 10)
    print("total", c.total())
    print("limit", LIMIT)
    print(c.who(), Cart.kind(), c.size)
    print(greet("bob"))


if __name__ == "__main__":
    main()
