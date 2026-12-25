import math

LIMIT = 4


class Base:
    def who(self):
        return "base"


class Cart(Base):
    """Keeps what the customer takes."""

    def __init__(self, title, items=None):
        super().__init__()
        self.title = title
        self.items = items or []
        self.__rate = 1.1

    def add(self, name, price=1.0):
        self.items.append((name, price))
        return self

    def total(self):
        return round(math.fsum(p * self.__rate for _, p in self.items), 2)

    def who(self):
        return super().who() + ":" + self.title

    @staticmethod
    def kind():
        return "cart"

    @property
    def size(self):
        return len(self.items)
