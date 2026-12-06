---
title: "A Compiler for Crypto Code"
date: 2026-12-06T14:50:02-05:00
draft: false
---

Writing cryptographic code is hard; it's a tired trope at this point to say
"don't roll your own crypto". But we use crypto every day. To access this blog
post you'll need to do a TLS handshake (which as I write this blog post, has
become contentious because elliptical curve cryptography is weaker than people
thought?). Your bank keeps your money secure, every internet company trusts that
HTTPS works, cryptocurrency only works because of strong cryptographic
primitives, the list goes on.

Most of the time, programmers work in high-level languages that are compiled
into machine code that runs on your computer. Same spiel as always, it's nicer
to write higher-level code than lower level code. However for crypto code, it's
not so great, because the compiler can break an assumption called
**constant-time selection**.

## Leaking Info

The way I was taught not to check for passwords is:

```rust
fn check_password(password: &[u8], guess: &[u8]) -> bool {
    for i in 0..password.len() {
        if password[i] != guess[i] {
            return false; // this leaks timing info
        }
    }
    true // they match
}
```

However, this is not ok because the comparison is not constant-time. Imagine
you're putting in your bank password at an ATM, which holds your personal
fortune ($39 and a pokemon card you bought when you were 5) and of course, you
can't let this get stolen. However, assume someone is always over your shoulder
watching you put in your password. Would you prefer:

1. After you put in an incorrect digit on the numpad, the ATM loudly announces
   "That's the wrong digit for digit number Y"

Or:

2. After you put in the password and hit enter, the ATM either says "wrong
   password" or lets you in?

Obviously number 2. Why? Because if you do number 1, then the person who's
watching you input your password can see which keypress you made, and then
whether or not it succeeds. After a keypress, if it's ok, the ATM won't say
anything. If it doesn't, then the ATM tells the person over your shoulder what
digit you tried where and why it's wrong.

What you want to do is make sure that every comparison for this password check
takes constant time:

```rust
fn check_password(password: &[u8], guess: &[u8]) -> bool {
    if password.len() != guess.len() { return false; }
    let mut diff = 0;
    for i in 0..password.len() {
        diff |= password[i] ^ guess[i];
    }
    diff == 0
}
```

And now you're good. Basically, we iterate through the length of the password
and stop breaking early, so we don't leak any timing information.

Sadly, this is also (amazingly) broken.

## Thanks LLVM

Looking at the code, you'd think there's no way this could be broken, but
interestingly enough, we can.

For more details, there's a great paper that explains this better than I can:
[What you get is what you C](https://www.cl.cam.ac.uk/archive/rja14/Papers/whatyouc.pdf).

```rust
pub fn check_password(password: &[u8], guess: &[u8]) -> bool {
    if password.len() != guess.len() { return false; }
    let mut diff: u32 = 0;
    for i in 0..password.len() {
        if password[i] != guess[i] { diff = 42; } // only change: change diff to a non-1 or 0
    }
    diff == 0
}
```

i586 (the first example in the paper, since it doesn't have cmov in constant
time):

```asm
.LBB0_3:
        incl    %edi
        cmpl    %edi, %eax
        je      .LBB0_8
.LBB0_4:
        movzbl  (%edx,%edi), %ebx
        cmpb    (%ecx,%edi), %bl
        je      .LBB0_3 # je is not constant time
        movl    $42, %esi
        jmp     .LBB0_3
```

For powerpc64:

```asm
.LBB0_3:
        bdz .LBB0_6
.LBB0_4:
        lbzu 6, 1(4)
        lbzu 7, 1(3)
        cmplw   7, 6
        beq     0, .LBB0_3 # beq is not constant time
        li 5, 42
        b .LBB0_3
```

riscv64:

```asm
.LBB0_4:
        lbu     a4, 0(a0)
        lbu     a5, 0(a2)
        beq     a4, a5, .LBB0_3         # beq is not constant time
        li      a3, 42
        j       .LBB0_3
```

x86_64 and aarch64 are fine on the rust 1.102 I have, but three targets I tried
out of 5 are completely broken. The version with `diff = 1` is only luckily safe
on every target because it's turned into a xor, which gives us back the behavior
of `diff |= password[i] ^ guess[i]`, the original code. However, this only holds
if `diff` can be 0 or 1; if it isn't (42 in this case), the compiler immediately
breaks the constant time property of the code, depending on the target.

## What now

I would insert a picture of an sad dog right now since that's how I assume you
and I feel. What the application developer wants is some way to "say" something
is constant time, and you must not break this invariant. Realistically, you'd
like to say: "This code cannot branch".

There are a few ways around this limitation:

1. Write it in assembly. Assembly is a high-level language, right?

If you write "volatile" assembly, you know the compiler won't optimize it away.
However, you have to write in assembly once for every target you support, and
you also have to provide interfaces to call your assembly.

2. Write it in an HLL but be very careful with monitoring.

You can write your code in a high level language as long as you use good static
tooling and test your code lots. You can use timecop from valgrind to test out
if your code is still constant-time.

3. Use annotations?

The What you see paper introduced a `__builtin_ct_choose` builtin for their fork
of clang, however I don't think this was ever upstreamed. Trail of Bits added a
`__builtin_ct_select` intrinsic to llvm. Since this is a builtin, it fast paths
to the right instruction (`cmov` in x86_64, `csel` in aarch64, etc), with a
polyfill bitwise. The thread seems to be stalled upstream but it would be nice
to get in: [Issue here](https://github.com/llvm/llvm-project/pull/166702).

## Formal Verification?

Some other ways around this involve formal verification; Microsoft recently
started rewriting its core cryptographic library, SymCrypt into safe Rust using
Aeneas. This allows them to write code in pretty much normal rust and get a lean
proof saying the code follows the lean proof.
[SymCrypt](https://www.microsoft.com/en-us/research/blog/rewriting-symcrypt-in-rust-to-modernize-microsofts-cryptographic-library/)

Pretty interesting I'd say.

Another fun library is:
[Verified Garbage](https://verified-garbage.dev/posts/announcing-verified-garbage/)
which is a formally verified cryptographic library that decides to eschew the
compiler completely and write a lean proof for each CPU it targets, and a proof
for each algorithm (and its primitives), and that the assembly generated is
constant time.

For this one though, since you've decided not to trust the compiler, you have to
basically rewrite the cpu, compiler, and algos in lean, and then make sure they
all work as you'd expect. It's a tall task.

I took a quick look at one algorithm and found a couple issues:
[Inefficient Squaring in idea.S](https://github.com/pyca/verified-garbage/issues/6822)
This reduced code size by about 75% for a function and improved runtime by
almost 50%. [PR here](https://github.com/pyca/verified-garbage/pull/7007).

You can formally prove things, but given how much a compiler does for you, it is
hard to leave behind.

## My try

Honestly, I hope these initiatives succeed. I'm really excited in seeing
`__builtin_ct_select`, along with its possible inclusions in the languages that
use llvm.

But it wouldn't be a fun blog post without a try. I decided to write a small
[rust backend](https://github.com/Takashiidobe/rustc_codegen_crypto), purely for
x86_64 (I'm patriotic if nothing else), that emits constant time crypto code.

For a small project, I was glad to get at least some competitive results. Rust
with llvm did much better (obviously) on dense scalar scheduling, but there are
a few cases where a domain-specific e-graph + constant-time audit actually beats
both stock `rustc` and `verified-garbage`'s hand-written assembly.

## How rustc_codegen_crypto works

Thankfully, we don't have too much to implement. Rustc already emits a nice
representation (MIR, its mid-level representation), so the project itself just
needs to turn that into assembly and link. I used `iced-x86` to emit assembly,
`object` to link, and cranelift's `regalloc2` for register allocation, so all of
that was easy enough to hook up.

The main thing then is the optimizations. This is where most people (myself
included) would bow out, but there's a nice library called `egglog` (not to be
confused with eggdog, as I am wont to do) that allows you to define a language
(basically your own IR) and then write rewrites, and the library takes care of
applying those rewrites for you.

With that, you can take the MIR, rewrite it algebraically (basically doing
mid-level optimizations like LLVM's instcombine) and also handle lowering rules
(kind of like LLVM's SelectionDAG), all in one. That means the actual code for
the compiler backend is only a few thousand lines of code. Not so bad, is it?

As well, to prevent emitting non-constant time instructions, there's a verifier
that makes sure the emitted instructions can't violate constant time
assumptions.

To end this post, I figured I'd add some cases where `rustc_codegen_crypto` does
better than even rustc:

### 1. Constant time borrow & min (`ct_lt_u64` / `ct_min_u64`)

Take this classic branchless unsigned less-than helper:

```rust
pub fn ct_lt_u64(a: u64, b: u64) -> bool {
    let borrow = (a ^ ((a ^ b) | (a.wrapping_sub(b) ^ b))) >> 63;
    borrow != 0
}
```

Stock `rustc` (LLVM) misses the Hacker's Delight borrow-bit identity and emits
all 7 instructions literally:

```asm
ct_lt_u64:
        mov     rax, rdi
        sub     rax, rsi
        xor     rax, rsi
        xor     rsi, rdi
        or      rax, rsi
        xor     rax, rdi
        shr     rax, 63
        ret
```

Because `rustc_codegen_crypto` runs `egg` equality saturation with a
`sub-borrow-bit` rewrite rule, it collapses the entire chain into `cmp` +
`setb`:

```asm
ct_lt_u64:
        cmp     rdi, rsi
        setb    al
        movzx   rax, al
        ret
```

### 2. ChaCha20 Quarter Round & 128-bit SIMD

On `chacha20_qr`, `rustc_codegen_crypto` uses non-destructive 3-operand `lea`
(`lea eax, [rdi+rsi]`) for additions, shaving latency compared to stock
`rustc`'s 2-operand `add`.

```asm
; rustc_codegen_crypto (1206 cycles)
        lea     eax, [rdi+rsi]
        xor     ecx, eax
        rol     ecx, 0x10
        lea     edx, [rdx+rcx]
        xor     esi, edx
        rol     esi, 0xc
        ...
```

On the 128-bit SIMD `chacha20_simd` fixture, llvm-mca says
`rustc_codegen_crypto` comes in at 1607 cycles vs. stock `rustc`'s 2053 cycles.

For almost everything else, rustc will win (obviously) but it can't provide
constant time guarantees, and it's nice how a little bit of egglog can provide
such a big punch.
