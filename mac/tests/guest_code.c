/* SPDX-License-Identifier: GPL-2.0-or-later
 * Functions standing in for the game's: compiled for x86-64 (System V) and run by the runtime's
 * CPU layer in test_guest_calls.cpp. Only the code is taken from the object file: no data, no
 * constants, no library. The first instruction is the way to guest_function below. */
__asm__(".text\n_first:\n\tjmp _guest_function\n");
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned u32;
typedef unsigned long long u64;
typedef long long s64;

static u64 add(u64 a, u64 b) { return a + b; }
static int negate(int a) { return -a; }
/* Every argument is folded in with its place, so that two exchanged ones show. */
static u64 many(u64 a, u64 b, u64 c, u64 d, u64 e, u64 f, u64 g, u64 h, u64 i) {
    return a + 2 * b + 3 * c + 4 * d + 5 * e + 6 * f + 7 * g + 8 * h + 9 * i;
}
static s64 small(signed char a, u8 b, short c, u16 d, int e, u32 f, _Bool g) {
    return (s64)a + b + c + d + e + (s64)f + (g ? 1000000 : 0);
}
static float scale(float a, float b, u32 count) { return a * b + (float)count; }
static double tenth(double a, double b, double c, double d, double e, double f, double g, double h,
                    double i, double j) {
    return a + b * c + d * e + f * g + h * i - j;
}
static double mixed(u64 a, float b, int c, double d, u8 e) { return (double)(s64)a + b + c + d + e; }
static _Bool is_odd(u64 a) { return a & 1; }
static void store(u32 *to, u32 value) { *to = value; }
/* The game calling what it was given: a callback, and an object by its vtable. */
static u64 call_back(u64 (*callback)(u64, void *), u64 value, void *context) {
    return callback(value, context) + 1;
}
struct Stream { void **vtable; };
static u64 use_object(struct Stream *stream, void *data, u32 size) {
    u64 (*read)(struct Stream *, void *, u32) = (u64(*)(struct Stream *, void *, u32))stream->vtable[2];
    float (*measure)(struct Stream *, float, double) =
        (float (*)(struct Stream *, float, double))stream->vtable[3];
    return read(stream, data, size) * 100 + (u64)measure(stream, (float)size, (double)size);
}
static u64 host_many(u64 (*f)(int, u8, u64, int, short, u64, u8, int), u64 a) {
    return f(-1, 2, a, -4, -5, 6, 7, -8);
}
/* What a variadic function reads: al, and the vector registers it counts. */
__attribute__((naked)) static u64 vectors_used(void) { __asm__("movzbl %al, %eax\n\tretq"); }
__attribute__((naked)) static double second_double(void) { __asm__("movaps %xmm1, %xmm0\n\tretq"); }
/* Its caller is told apart by the return address on the stack. */
__attribute__((naked)) static u64 leaf(void) {
    __asm__("pushq %rbp\n\tmovq %rsp, %rbp\n\tmovq %rdi, %rax\n\tpopq %rbp\n\tretq");
}
__attribute__((noinline)) static u64 calls_leaf(u64 a) { return ((u64(*)(u64))leaf)(a) + 10; }

/* upstream's bbport/tests/test_coop_hooks.cpp writes these four itself */
__attribute__((naked)) static u64 hook_add(void) { __asm__("movq %rdi, %rax\n\taddq %rsi, %rax\n\tretq"); }
__attribute__((naked)) static u64 hook_plain(void) { __asm__("movq %rdi, %rax\n\taddq %rsi, %rax\n\tretq"); }
__attribute__((naked)) static u64 hook_answer(void) { __asm__("movl $42, %eax\n\tretq"); }
__attribute__((naked)) static u64 hook_chosen(void) { __asm__("movl $42, %eax\n\tretq"); }
__attribute__((naked)) static u64 hook_relative(void) { __asm__("leaq 0(%rip), %rax\n\tretq"); }

void *guest_function(int which) {
    switch (which) {
    case 0: return add;
    case 1: return negate;
    case 2: return many;
    case 3: return small;
    case 4: return scale;
    case 5: return tenth;
    case 6: return mixed;
    case 7: return is_odd;
    case 8: return store;
    case 9: return call_back;
    case 10: return use_object;
    case 11: return host_many;
    case 12: return vectors_used;
    case 13: return second_double;
    case 14: return leaf;
    case 15: return calls_leaf;
    case 16: return hook_add;
    case 17: return hook_plain;
    case 18: return hook_answer;
    case 19: return hook_chosen;
    case 20: return hook_relative;
    }
    return 0;
}
