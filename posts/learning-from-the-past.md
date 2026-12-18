---
title: "Learning from the Past"
date: 2026-12-16T22:33:32-05:00
draft: false
---

"Those who do not learn from history are doomed to repeat it". I needed an
ominous quote to start off with (cue the thunder in the distance and a stormy
backdrop, with raindrops sliding down a windowsill).

Apparently the actual quote is "Those who cannot remember the past are condemned
to repeat it". In computing the aphorism rings true. In 1968, Myer and
Sutherland coined the term "Wheel of Reincarnation" to explain the cycle of:

1. offloading a behavior off the CPU into a specialized unit
2. that specialized unit gains features to become faster
3. the specialized unit has become a CPU
4. merge the two since this is too complicated

There have been a lot of great ideas floating around in CS that are just itching
to be rediscovered. Lots of the good ones are instant classics, but there are
plenty that aren't so well known but are still good to know about. To compile
those, I decided to make an archive of mailing list discussions from a few high
signal mailing lists (linux, LLVM, postgres, gcc, glibc, oss-security,
metzdowd-cryptography, yarchive (an archive of old usenet posts)), and then put
it online. The link is here: [archive](https://archive.takashiidobe.com/). It
has an FTS5 sqlite search index, so you can search for your area of interest,
and everything is nicely formatted, with metadata for every email, syntax
highlighting for code blocks, summary tags for quotes, and pruning of "less
interesting" emails.

But of course I'm not willing to sift through hundreds of thousands of
discussions. What do you do when you need to find interesting stuff in a sea of
noise? Turn to a classifier.

## Classifying

First things first is to figure out what I deem "interesting", capture it, and
then use it. I wanted deep technical discussion about design, less so about code
patches, which helped remove most email threads immediately since they would
discuss code patches. Afterwards, I thought back to some email threads I
enjoyed, and then told an AI (gpt-6 luna in this case) to grade some periods of
time where I knew these posts would show up, and give a grade from 1-100.
Basically all of the gems I was thinking of showed up, so I decided to widen the
net and find more discussions that I thought would be interesting. Here are some
fun ones (there are many more) I found along the way:

## Panning for Gold

### [Array bounds checking](https://archive.takashiidobe.com/posts/array-bounds-check)

In this comp.risks thread (from 1987), Henry Spencer talks about bounds
checking, and he talks about how every compiler for PL/I he has seen turns off
bounds checks because compilers can't eliminate many of them at compile time.

He also points out that Multics, written in PL/I which has had bounds checks
since the 60s is fine because it runs on special hardware; compared to C and
Unix, which run on anything and are everywhere, hinting at worse is better.

Then he says the real gem of this discussion:

"My personal conjecture... something like 90% of the run-time checks could be
eliminated at compile time, and about 90% of the remainder could be eliminated
by reprogramming that would make the program clearer to the compiler (and
incidentally to the humans) while leaving efficiency unaffected, The remaining
1% might require a way to tell the compiler 'believe me, it's right'"

Sounds familiar? Yeah, sounds a lot like what rust got to with llvm support:
[Chandlerc on bounds checking](https://chandlerc.blog/posts/2024/11/story-time-bounds-checking/)
to me.

He also says that the compiler should never generate a run-time check, that this
should be considered a fatal error, and it's not realistic to eliminate all
run-time checks from arbitrarily complex programs. If you believe the link
beforehand, and think the orthodoxy got this one right maybe a few years ago, it
took from Multics to now (60 years), and this idea has been swimming around
since then, with someone opining in the 80s how the 60s were better.

Makes you rethink team Unix.

### [Can C Reliably Zeroize Sensitive Memory?](https://archive.takashiidobe.com/posts/can-c-reliably-zeroize-sensitive-memory.html)

This thread asks this fairly straightforward question:

```c
int encrypt(const void *key) {
  puts(key); // Normally we'd encrypt here
}

int main(void) {
  char key[16];

  strcpy(key, "secretkey");
  encrypt(key);
  memset(key, 0, 16); // what happens here?
}
```

Does this program do what you expect? So you expect it to encrypt a key and then
clear its buffer don't you? Wrong, the compiler actually deletes the memset
because it's not observed.

Many security experts have long declared a war on compilers, and this is a good
reason why, why can you randomly delete parts of this program? Compilers do what
they want to for optimization purposes.

What was the fix? Introduce `memset_explicit` in C23, which is an "optimization
barrier".

This isn't the only example, take this program:

```c
#include <stdio.h>

struct device {
    int status;
};

void process_device(struct device *dev) {
    // deref before NULL check
    int current_status = dev->status;

    // check for null is deleted by compiler
    if (dev == NULL) {
        printf("Error: Device is NULL!\n");
        return;
    }

    printf("Status: %d\n", current_status);
}

int main() {
    process_device(NULL);
    return 0;
}
```

By default, this program sees `dev->status`, and assumes that since
dereferencing `NULL` is invalid, it deletes that block completely, and then
moves onto the next part of the code. However, in embedded systems and kernels,
you can dereference null pointers just fine. Sadly, the compiler will delete
away.

Same thing as before, the compilers introduced
`-fno-delete-null-pointer-checks`, which preserves this behavior.

When will compiler devs ever learn?

### [How to use nontransitive comparators to crash glibc](https://archive.takashiidobe.com/posts/how-a-nontransitive-comparator-can-break-glibc-qsort-s-bounds.html)

```c
int cmp(const void * const a, const void * const b) {
    return *(const int *)a - *(const int *)b;
}
```

What's wrong with this comparator? That's right, it can integer overflow. In
glibc, this also used to let you crash your system. The reporters showed:

```sh
$ while true; do n=$((RANDOM*64+RANDOM+1)); prlimit --as=$((n*4/2*3)) ./qsort $n; done
Aborted (core dumped)
Aborted (core dumped)
Aborted (core dumped)
```

You'd assume this would only have UB, but in this case glibc had a missing
bounds check in insertion sort, which could corrupt adjacent heap metadata or
segfault.

This one is amusing given the post we started off with, but this is just the tip
of the iceberg in terms of C weirdness.

### [Making Integer Overflow explicit in the Kernel](https://archive.takashiidobe.com/posts/making-integer-wraparound-intent-explicit-in-the-linux-kernel)

Kees Cook suggests making integer overflow explicit in the kernel. This thread
is met with a stone cold hard Linus Torvalds immediately.

Cook notes that Linux has very few intentional overflows with signed
calculations, and wants to annotate arithmetic that "wraps" with a new `__wraps`
attribute. Linus counters by saying that wrap around is well-defined (the C
standard necessitates it for unsigned numbers, and the kernel compiles with
`-fwrapv` to force wrapping for signed numbers). He then says "a tool that
complains about wrap-around in the above is absolutely broken sh\*t and needs to
be ignored".

Classic Linus.

Ignoring Linus' ranting for a moment, this discussion is interesting because
their discussion is really about implicit vs explicit behaviors in programming
languages, and is just an irreducible conflict in PL design. Cook is from Chrome
and espousing the Rust, explicit style.

Rust has:

- `Wrapping<T>` to indicate a type has wrapping arithmetic
- `Saturating<T>` to indicate a type should saturate instead of wrap
- `Checked<T>` (doesn't exist but you can make one) to panic on overflow
- `Overflowing<T>` to return a flag when you want to know if a result
  overflowed.

Because it has integer overloading, these are all fine and capture useful
semantics about your underlying type. On the flip side, this means any
arithmetic operation does something differently based on context, even the same
integer.

C basically chose `Wrapping<T>` and it's implicit. You can use checked,
wrapping, overflowing functions, but they're all function calls (noisier) and
opt-in, while the common case, Wrapping, has no noise and is implicit. Rust has
that behavior, but you can also override it for a specific value.

This means clunkiness during conversions and different behavior: If you unwrap a
`Saturating<T>` and `Wrapping<T>`, you can get a different result than if you
added two `Wrapping<T>`s, because if a saturated integer saturates, it drops the
amount it wrapped:

- 200 + 100 = 255 (for saturating arithmetic)
- or is 200 + 100 = 300 -> 44? (for wrapping or modulo arithmetic)

Also, if you choose to do: `Wrapping<T> + Saturating<T>`, what is the return
type? If you force an explicit type, i.e.
`Wrapping<T> + Saturating<T> = Wrapping<T> | Saturating<T>` then you force noise
and cognitive decision making. But if you implicitly choose one, you're opting
into different behavior. It's not so simple is it?

There's similar issues with Checked and Overflowing, where you can introduce
panics where you wouldn't normally for checked, and overflowing depends on
whether or not you use the carry flag at all.

It's not so simple is it?

### [Group By Ordering: Selectivity, Indexes, and Planner Tradeoffs](https://archive.takashiidobe.com/posts/postgresql-group-by-ordering-selectivity-indexes-and-planner-trade-offs)

In this Postgres thread, there's a good discussion about how the query planner
should optimize queries with `group by`, but it works for really any query that
returns the same value.

Imagine you have a query where you `group by a, b, c`. Well, if you group by
`c, b, a`, there's no real difference for said query. So the planner should try
every ordering to find the cheapest plan if there's a huge difference, and
otherwise bail if it's too expensive to materialize all the plans.

Generally queries want to be more selective up front, so imagine the table has
1000000 rows, and there the column a has cardinality of 1000, and b has 100 and
c has 50 distinct values. You'd prefer (a, b, c) at first. However, imagine `b`
provides no extra selective power (b is perfectly correlated with a). In such a
case, making a group by of (a, b, c) actually is worse than (a, c, b), because C
filters more rows out earlier.

So you don't actually know which path is going to be most profitable based on a
simple distinct count. You need to use summary statistics to know which rows are
colocated, and then sort by colocated rows for your query. And of course,
sorting combinations is `n!`, so you run into combinatorial explosions. But you
can make queries **considerably** faster if you get better selectivity early on,
so it is worth the cost. In a high-dimensional query, you have to know when to
keep searching and when to give up, and heuristics are the only way out. There's
no real good answer, which keeps database development hard.

### [Concurrent Hash Index Splits and Locking Invariants in PostgreSQL](https://archive.takashiidobe.com/posts/concurrent-hash-index-splits-and-locking-invariants-in-postgresql)

How do you make hash indexes suitable for production? This thread discusses the
trickiness of making buckets visible or not during MVCC (Multiversion
concurrency control). Given MVCC in postgres makes potentially many versions of
the same tuple visible at the same time, we need to find a way to make a tuple
visible while a hash table's bucket is splitting (similar to a btree page
split).

In particular, say there's a reader that's reading a tuple before a bucket
splits (due to resizing) and one after, with one write in between, so the first
read must observe the old state, and the second read must observe the new state.
How do we do this? One way is with flags. While moving the current page, you pin
the old page, mark it in progress of a split, so any readers have to read both
the old and new page, since the tuples may currently be moving. After the move
completes, the flag can be unset, and reads can continue as normal. Afterwards,
tuples can also be vacuumed away. If you don't do this right, you can end up
with incorrect behavior. MVCC makes it hard to verify that you did the right
thing.

### [LICM as Canonical Form](https://archive.takashiidobe.com/posts/llvm-licm-canonical-form)

LICM stands for loop invariant code motion: it means you hoist operations inside
a loop outside of the loop if they are invariant (never change). Code motion
means you move code around.

So:

```c
for (int i = 0; i < n; i++) {
    int y = 20;
    printf("%d\n", i + y);
}
```

Can be turned into:

```c
int y = 20;
for (int i = 0; i < n; i++) {
    printf("%d\n", i + y);
}
```

Which simplifies the code when lowering because you don't have to worry about
whether or not y is always live or not, since its hoisted out.

However, think about this code:

```c
for (int i = 0; i < n; i++) {
    if (always_taken) continue;
    sum += a[i];
    length = a.length;
    if (i >= length) break;
}
```

Because always_taken is always taken, we can't hoist the `length = a.length`
line, since the loop hits that decl 0 times.

So LICM has to be conditional; it has to be "profitable" to hoist the loop out
before you should decide to do this.

In LLVM, this thread notes that LICM was made to "almost always" run even when
it was locally unprofitable for the pass, because subsequent passes would
require LICM to hoist out variables in order to work (loop unrolling, scalar
evolution). Afterwards, the middle-end would undo such loop hoisting if it
wasn't profitable.

This leaves LICM forced into its current behavior, because other passes "rely"
upon it doing its work that is unprofitable for itself. So if you see an
optimization that improves the performance of LICM by getting it to fire fewer
times, you can cause a pessimization in a downstream pass, which came to rely
upon LICM's behavior, because that makes their passes easier to write (fewer
cases, i.e. "canonicalization", normalizing input).

Ideally passes should be able to run in any order. However, LLVM has to run
passes in a specific order, and behavior like this makes it hard to change the
actual behavior of certain passes.

To this day LICM is still stuck being somewhat of a canonicalizing pass, so this
proposal of removing it from that duty didn't work out.

### [LLVM Poison, Select, and the Semantics of Undefined Behavior](https://archive.takashiidobe.com/posts/llvm-poison-select-and-the-semantics-of-undefined-behavior)

This LLVM thread discusses the semantics of poison and select.

For example:

```c
int printf(const char *, ...);
int foo(int x0) {
   int x3 = x0 >> 27;
   int x4 = x3 - 27;
   int x2 = x4 ? x4 : (1 >> x4);
   int x1 = x2 != 0;
   return x1;
}
int arg;
int main (void) {
   int x1 = foo(arg);
   printf("%x\n", x1);
   return 0;
}
```

When translated:

```llvm
define i32 @foo(i32 %x0) #0 {
entry:
   %shr = ashr i32 %x0, 27
   %sub = add nsw i32 %shr, -27
   %tobool = icmp ne i32 %sub, 0
   %shr1 = lshr i32 1, %sub
   %cond = select i1 %tobool, i32 %sub, i32 %shr1
   %cmp = icmp ne i32 %cond, 0
   %conv = zext i1 %cmp to i32
   ret i32 %conv
}
```

Note that the C program has no UB because `%shr1` is never "selected" by the
select. Thus, this program itself is well-formed, always.

In LLVM, returning poison means the program has undefined behavior; poison is
defined as taint, it poisons any operation that uses it. However, select and phi
nodes are immune, unless they return the value that has poison. If poison
propagated through select, a program not containing UB could be labeled as one
that did, and optimizations would have to be more pessimistic about what they
could return.

This also has some implications for optimizations; you can turn `a && b` into
`select i1 %a, i1 %b, i1 false`, but you can't turn the select into
`and i1 %a, %b`, unless `%b` cannot be poison when `%a` is false. So poison is a
barrier for some optimizations, and containing it within selects or phis
prevents it from escaping when it shouldn't, but optimizations have to carefully
handle poison.

One other interesting thing is that it's totally fine to transform a poisonous
program into a less poisonous one, but it's not ok to do the reverse (turn a
valid program into one with UB).

### [LLVM IR Canonicalization: Selects, Boolean Math, and Lost Range Information](https://archive.takashiidobe.com/posts/llvm-ir-canonicalization-selects-boolean-math-and-lost-range-information)

This thread discusses canonicalizations, the normalizations from the LICM
discussion. Let's answer the questions discussed:

Which, if any, of these is canonical?

(zext means zero extend)

1. Is a zext simpler than a select?

```llvm
a. define i32 @sel_1_or_0(i1 %a) {
  %b = select i1 %a, i32 1, i32 0
  ret i32 %b
}

b. define i32 @sel_1_or_0(i1 %a) {
  %b = zext i1 %a to i32
  ret i32 %b
}
```

I prefer the select here, but technically the zext is easier to lower (set an
i32 to 0 or 1 and then return it). The select is `if (a) { a } else { b }`,
which requires keeping a branch.

2. What if we have to 'not' the bool?

```llvm
a. define i32 @sel_0_or_1(i1 %a) {
  %b = select i1 %a, i32 0, i32 1
  ret i32 %b
}

b. define i32 @sel_0_or_1(i1 %a) {
  %not.a = xor i1 %a, true
  %b = zext i1 %not.a to i32
  ret i32 %b
}
```

But if you have to not a select, it's foldable into the select (flip the cond or
the branches). Otherwise the `zext` requires another instruction, so keeping the
select is better.

Then the quiz goes into sign extension (sext), which is pretty much the same.
There are some more interesting ones like:

3. Choose {0,1,2} based on 2 bools?

```llvm
a. define i32 @sel_sel(i1 %a, i1 %b) {
  %zexta = zext i1 %a to i32
  %sel1 = select i1 %a, i32 2, i32 1
  %sel2 = select i1 %b, i32 %sel1, %zexta
  ret i32 %sel2
}

b. define i32 @sel_sel(i1 %a, i1 %b) {
  %zexta = zext i1 %a to i32
  %zextb = zext i1 %b to i32
  %add = add i32 %zexta, %zextb
  ret i32 %add
}
```

In which case the zext form is probably better, but whether or not select is
"more canonical" depends a lot on whether or not other instructions that use its
inputs and outputs can be folded into it.

Chris Lattner says you should canonicalize towards the conceptually most
strength reduced operation, and so `zext` is simpler than `select` so it should
be more canonical when it applies.

Krzysztof mentions that canonicalization should aim at making it easy for the
rest of the compiler to reason about the code, which is my position; I prefer
selects over zexts even if the `zext` is "simpler" and more strength reduced,
because it allows for more optimization opportunities. You can also turn a
select into a `zext` later anyway.

Sanjay mentions that the middle end should prefer select, and the DAG (lowering)
should prefer boolean math, so it depends where in the pipeline you're at.

In my opinion, this discussion is really hinting at the tradeoffs of
canonicalization.

LLVM generally canonicalizes early in the middle-end, and then tries to optimize
off certain forms, and might undo some optimizations (as seen in the LICM
discussion). However, there's another way of looking at equivalent forms, using
equality graphs. Instead of having "one representation" for an instruction
active at a given point, you can keep all of the representations around and then
choose the best lowering based on some cost metric.

LLVM's choice of canonicalizing early can miss certain optimizations, but makes
your pipeline more straightforward because there are fewer forms to work on.
Egraphs don't really have canonical forms, but they can have a lot more memory
usage because they keep multiple forms of an instruction around, in case one can
be more optimized than another. It can depend on what you want, and more modern
compilers may choose a hybrid approach of code motion and other passes while
combining with egraphs to have less of a difficult time lowering.

Compiler dev is pretty interesting.

## More gold?

There's plenty of other interesting discussions in the website; I only picked a
few discussions to keep this post reasonable in length. I hope any readers pick
a few discussion they like and enjoy the discussions too.
