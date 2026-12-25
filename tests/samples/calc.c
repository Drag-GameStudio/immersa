/* A small program for tests/real_changes.py */
#include <stdio.h>
#include <stdlib.h>
int factor = 4;
__attribute__((noinline)) int show_price(int n) { int p = n * factor; printf("price of %d is %d\n", n, p); if (p > 1000) printf("expensive\n"); return p; }
__attribute__((noinline)) int fib(int n) { return n < 2 ? n : fib(n - 1) + fib(n - 2); }
__attribute__((noinline)) const char *word(int n) { return n > 5 ? "many" : "few"; }
int main(int c, char **v) { int n = c > 1 ? atoi(v[1]) : 3; int s = show_price(n); printf("fib %d\n", fib(n)); printf("sum %d\n", s); printf("%s\n", word(n)); puts("done"); return 0; }
