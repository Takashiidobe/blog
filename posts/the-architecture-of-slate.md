---
title: "The Architecture of Slate"
date: 2026-12-22T07:58:46-05:00
draft: false
---

The number one rule of software development: make it flexible where it counts,
and don't worry about the rest (Source: me, 5 seconds ago). Did you know that
Lattner and Adve, before making LLVM its own project, investigated trying to
push their changes upstream to gcc? The gcc folks didn't want a modular
compiler, and ever since then there have been two different camps. If only
they were flexible enough when it counted we would be complaining twice as
much about gcc as we do gcc and clang.

LLVM became famous for its three-phase model:

1.  Frontend -> LLVM IR (frontend)
2.  LLVM IR -> Optimized LLVM IR (middle-end (target independent))
3.  LLVM IR -> machine code (lowering (target dependent))

gcc ended up adopting a similar architecture eventually, but it used to be
pretty much:

1.  Frontend -> untyped target specific IR
2.  target specific IR -> machine code

And so llvm became loved by the developers, many languages now have llvm
frontends (more than I can count), and more people than ever also complain
about the compilation times of llvm too. llvm's architecture made it a global
watering hole to discuss optimizations, and with strong compatibility
guarantees, people could build projects that hooked into any part of the
pipeline they wanted.

I actually ended up making the same mistakes as gcc in my design of slate, and
I figured it'd be instructive to discuss why compiler architecture really
matters.

Let's begin.

## The Start

To get a project off the ground, you want to rely on dependencies as much as
possible. For Slate, a C to Rust compiler, you'll obviously want a C and Rust
compiler to rely on. I chose clang and rust to start out with. Easy. Next is
breaking down the problem; to turn C to Rust:

1.  Parse C (into some representation)
2.  Emit rust from that representation
3.  Profit?

So you have three questions: how to parse C, what should the represented C
look like, and then how should you emit rust from that representation? Parsing
C is extremely hard, and people will do it better than me. So, lets lean on
clang. Clang offers many representations into the C you compile, either an
AST, IR (Clang IR), LLVM IR, or assembly are common. We can ignore the last
two since they're too low level to generate readable source languages from,
they both delete syntactic information that would be useful and capture what a
program does.

That leaves us with the AST or the IR. I started with Clang IR. Although it
comes after the AST, it handled some target specific lowering that made it
easier to get started. However, the main drawback of Clang IR is that it's
unstable; clang has emitted the AST for a long time now whereas default builds
of clang do not emit clang IR. That means people had to compile clang from
source (ouch), and slate had a C dependency it couldn't control. As well,
Clang IR doesn't lower all of C, so I ran into a bunch of issues where gcc's
test suite that clang could lower just fine couldn't be emitted as clang IR.

Macro provenance also required a libclang plugin to properly work (tracking
macros to lift them later), and the kicker, clang IR couldn't translate large
projects (it would OOM) on projects like sqlite or redis, which I worked
around by having a temporary fork of clang IR.

Back to the drawing board.

At this point, the architecture went something like:

    C -> Clang AST -> Clang IR -> slate -> Rust

(Clang IR keeps around the AST and I kept it around for querying for
information the IR didn't provide)

I decided to scrap the idea of relying on clang and build my own parser. This
is quite the task (I'm still working on it) and having to handle all the
flags, attributes, types that clang would is a mountain to climb. However, I
got to design the parser to fit my needs better. This was key for the next
design.

## Rewrites

The emitted Rust looked pretty bad, as you might expect. Some C constructs are
awkwardly represented in rust (e.g. `i++`). As well, Clang IR is SSA, so it
mangles variable names and emits a lot of temporaries that the programmer
didn't write in their C. To handle this, I added rust rewrites that would turn
certain matters like `loop { if ... }` to while, and other rewrites like
recovering variables. However, this was from rust to rust, so slate needed a
separate rust to rust parsing pipeline. As well, rewrites can delete syntactic
information, since if the programmer wrote `while (true) { if ... }` they
might've written it that way even if we could hoist the first line to the cond
for some purpose, who knows.

As well, my first version of the rewrites engine, Rust to Rust, required
parsing "lowered" rough rust, and then parsing it into memory again, and then
running each of my \~60 passes to fixpoint (until stable). So ordering
mattered, e.g. you wanted to inline temps that could be created by any pass
that "simplified", and you needed to run some passes before others, otherwise
they didn't work that well.

The real problem was the time complexity; with 60 passes, we had to parse C,
emit rough rust, then reparse and reemit rust 60 times, with each pass doing
an O(n) pass through the emitted code. That meant that something like sqlite,
which takes about 3s to emit -O2 code for on my machine took around 10
minutes, and emitted subpar code. Something needed to change.

At this point, here's the architecture:

    C -> Clang AST -> Clang IR -> slate -> Rust -> Slate Rewrites -> Rust

## Rewrites V2

Around this time I was thinking about how to make the rewrites engine more
"lazy". Basically, if you don't rewrite a node, you shouldn't pay the cost of
having to reparse it again. This got me into salsa, and so I rewrote the
rewrite engine in salsa; where you write a "database" and salsa takes care of
the laziness for you. Perfect fit, I thought, so I rewrote my pass engine in
salsa, and at the cost of much complexity, it was able to actually compile
sqlite in reasonable time (a few minutes, down from 10), but the other
problems didn't disappear, like pass ordering and deleting syntactic meaning.
Also, adding a new pass could shift code, so some optimizations would stop
firing by adding a new pass. I was still unhappy, but it was passable.

Architecture again:

    C -> Clang AST -> Clang IR -> slate -> Rust -> Salsa (Lazy) -> Rust

## Worklist rewrites

After weeks of tinkering followed by weeks of hammock driven development, it
was clear the salsa engine had to go. It was far too complicated and didn't
really have the performance I wanted; to say you should be ok with a 30x+
penalty on transpilation speed compared to compiling optimized code was far
too much. I wanted to have many more rewrites, and this approach wouldn't
scale in terms of complexity of the code.

I read up on LLVM's worklist algorithm, and implemented a simple one for
slate:

1.  push the entire program as nodes to the worklist
2.  define a list of passes at different priorities that apply only on some
    nodes
3.  pop a node, and then check if any passes apply to it. If so, pick the
    highest priority one, then readd the node and its neighbors to the queue.
4.  Rinse and repeat until termination

This is a really simple algorithm; it works extremely well, and performs even
better. The tricky part about coding it up is remembering which nodes affect
their neighbors, and roughly how to prioritize rewrites, but other than that,
it worked like a charm. Compile times fell considerably, and I was even able
to default apply rewrites. Before this point, most of the test suite was
emitting pre-rewrite code for speed reasons, but now, I could turn on rewrites
and check the test suite I had with rewrites on.

This worked well enough that I was happy (for now).

    C -> Clang AST -> Clang IR -> slate -> Rust -> Worklist -> Rust

## Own the Parser

Even though clang's parsing is a useful dependency, it doesn't fit a source to
source translator. Clang AST is built for lowering. It resolves macros ahead
of time (something slate doesn't want since macros provide syntactic
information that a programmer wants to preserve), and only some comments (it
misses free comments, not attached to a node) and also will change the meaning
of some types (such as char). To make a clean translation from source to
source, slate needs to be able to keep all of that information to inform
translation to rust.

I still liked the idea of emitting a "direct IR", a kind of LLVM IR of my own.
However, it would need to preserve syntactic elements, macros, and lower to
unambiguous types, since rust has fixed width integer types, unlike C. So, I
created my own IR that captured the syntactic information I needed, and
combined it with semantic information that Rust would need that C might not.

So, I bit the bullet and spent a little over a month writing a new parser.
Slate's new IR would be the interface boundary between lowering/rewrites and
the frontend (the new parser). This means the architecture looks like:

1.  C -> Slate parser -> Slate AST -> Slate IR
2.  Slate IR -> slate -> Rust
3.  Rust -> rewrites -> Rust

The parser also handles macro provenance and different spellings; it can keep
a C type and a "rustish" type. This allows slate to handle target-independent
translations of code (slate's merge feature) without ballooning source code as
well, since the lowerer can choose the rustish type for a single target
translation or some type that works on multiple types for a multi-target
translation.

### Slate's IR

Slate's IR captures a way to keep C meaning that Rust could use for
compilation or for ease of translation. This matters both when choosing types
for different targets and when emitting Rust that preserves the behavior of
the C program.

The target-width problem is easy to see with `size_t`:

``` c
size_t x = 52;
```

On my x86_64 Linux computer, `size_t` is 64 bits, so a single-target
translation can just use the width-encoded Rust type:

``` rust
let x: u64 = 52;
```

For a translation intended to work across targets, Rust's `usize` is a better
fit: its width follows the target just as `size_t` does in C. Without the C
type information, a translator could instead emit target-specific
declarations:

``` rust
#[cfg(any(target_arch = "x86_64", target_arch = "aarch64"))]
let x: u64 = 52;
#[cfg(any(target_arch = "x86", target_arch = "arm"))]
let x: u32 = 52;
```

Slate IR can retain both the original C type and a Rust type. That lets the
lowerer choose a concrete width for a single target, or use a better width
dependent type for a multi-target translation. The same IR can therefore
support both outputs without duplicating the source declaration for each
target.

It also records what arithmetic means in the source language. Consider:

``` c
int increment(int x) { return x + 1; }
```

In C, signed overflow is undefined behavior by default. Slate makes that
policy explicit in its IR:

``` text
add<i32, overflow=ub>(read<i32>(%1), const<i32>(1))
```

The `overflow=ub` annotation says what happens if `x` is `INT_MAX`: the
operation is undefined, so the translator must preserve the compiler's freedom
to assume that overflow does not occur. If the C program is compiled with
`-ftrapv`, the same addition is instead represented as:

``` text
add<i32, overflow=trap>(read<i32>(%1), const<i32>(1))
```

Unsigned arithmetic has a different rule. For

``` c
unsigned int increment(unsigned int x) { return x + 1; }
```

The IR uses `overflow=wrap`, because unsigned overflow is wrapping in C.

This is a useful example of what the IR preserves: the operation and its type
are not enough on their own; extra information also affects the program's
meaning. By recording that policy explicitly, Slate can distinguish undefined,
trapping, and wrapping arithmetic and lower each case accordingly, or improve
lowering for multi-target builds.

Another big perk of this was developing slate and its parser in unity; if I
wanted a better syntactic translation, I would look through the parser and see
the best place to put it, making feature development considerably easier and
less bug-prone. The con is handling all of clang's scope, which is huge.

## Minimizing rewrites

With Clang out of the picture, the parser allowed me to work on improving the
generated source code considerably. Comments, enum names, attributes, etc,
were all back in the picture. I decided to put most of the complexity in the
parser, to alleviate lowering; there was quite a bit of work to handle
migrating from clang IR to slate's new IR, but this lowered complexity of the
lowered code considerably and helped find quite a few bugs that I gladly
squashed. Shunting complexity to the parser also deleted the need for many
rewrites, since slate's parser could capture the "original" representation,
and slate could more faithfully lower these without needing a rewrite, since
information was kept and passed down, not lost. This step didn't change the
architecture, but made me consider if rewrites should work on rust to rust;
since we can capture all the information we want in slate's IR, rewrites could
actually be fused with lowering.

## Worklist on strike

While the worklist algorithm for rewrites worked well, it was still a
performance, memory, and complexity bottleneck. Since slate IR could capture
all the information of the C as needed, there was basically no need to rewrite
any code, since we want to preserve syntactic and semantic meaning. After
deleting a large swath of passes I thought about just fusing rewriting and
lowering, and deleting the rewrites.

By being able to capture all of the meaning in slate's IR, slate's rewrites
became more and more minimal until I decided fusing was possible. Basically,
lowering would take care of the rewrites (only on synthetic nodes that
lowering itself would introduce to handle visiting a C node that didn't have a
1:1 translation). Then lowering would have enough information to emit clean
Rust right there, instead of shunting to a different subsystem, so I did that.
Compile times and memory usage improved considerably, and sqlite compiled in
about 20s or so with this change.

I ended up writing slate IR to slate IR passes: there are two sides, an
analysis (fact-finding) part, and a transformation part that runs after, to
rewrite the IR. This captures most of what the old rewrite engine used to do,
and combined with fusing the lowering specific rewrites into lowering, we get:

1.  C -> Parser -> AST -> IR
2.  IR -> Analysis -> IR
3.  IR -> slate -> Rust

## The AST gets bloated

Clang basically parses, does semantic analysis, and then emits an IR. However,
getting from the AST to the IR is complicated. In slate's case, after adding
features, I kept adding side "metadata" tables to the AST which semantic
analysis would use to then emit IR. It would be better if slate had a better
representation of responsibility, since the metadata was getting unruly.

One way around this is to create another language, a higher level IR, that
captures all the information required and codifies it. That way, you have more
of an interface boundary between the AST and its IR and lower how complicated
it is. The HIR would capture all the information required and provide a more
direct lowering path to the IR.

With this, the architecture became:

1.  C -> Parser -> AST -> HIR -> IR
2.  IR -> Analysis -> IR
3.  IR -> slate -> Rust

This complicates the architecture diagram but it's worth it; I ended up
finding a few dozen bugs hiding in semantic analysis that were hard to test or
see. Refactoring tends to find those, as a reward for finding better
abstractions for your code.

## Testing

Up until this point I had been using gcc's C tests and hand written fixtures,
tested with filecheck. I had around a million lines of test code, and over a
million comments that were filechecked. However, the current architecture only
has one entry point, C code. I also had no real way to "prove" that analyses
and transforms were correct.

All tests are basically end-to-end tests, because they start with a
combination of C, targets, and flags and end up executed against a machine
(virtual or not) to test the behavior of the program between C and Rust. This
is useful because slate has an oracle (C compilers compiled code against Rust
compiled code), but testing is slow; at least it takes a couple hundred ms to
compile and run rust code and c code, given we have support crates to link
against. Even fully optimized on my machine, I can only test around 10 C files
a second that are uncached (not already translated). The test suite runs fine
with caching, but fuzzing isn't fast enough.

How do you get around this? Don't parse C code (since its somewhat expensive)
and don't lower slate IR to rust (since that's the most expensive part of the
pipeline).

I wrote a fuzzer, validator, interpreter, mutator for slate IR. This allowed
me to find bugs as fast as the interpreter could run; around 20k tests per
second. As well, I wrote a lifter back from the IR to C, so test cases could
be lifted back to C and then saved as regression fixtures so the same bug
doesn't show up again.

Within a couple of days, plugging this into my analysis, this ended up finding
over a dozen bugs. There's more features to add, but it even found bugs in
LLVM as well, where clang's compilation of C code ended up incorrect. I didn't
end up using an SMT solver like llvm's alive, but rather by defining
"interesting" edges and transitions for nodes, which allows it to run almost
instantly but still find counterexamples if a transformation isn't valid.

One recent counterexample came from `truth-locals`, a pass that narrows an
integer local to `bool` when it appears to be used only as a condition. IR
mutation fuzzing produced a volatile write to an `i16` local:

``` text
let %8 f8: i16 = ...;
write<i16, volatile>(%8, 0);
```

The pass narrowed the local to `bool`, turning the two-byte volatile write
into a one-byte write. The bug was that the pass checked whether the local
itself was volatile, but volatility was recorded on the individual IR access.
It therefore counted this volatile write as an ordinary use and decided
narrowing was safe. The fix made volatile and atomic reads and writes
disqualify a local from narrowing.

I've said before that fuzzing is like seeing the future because it helps you
predict future bugs. Some bugs fuzzing found were very shallow that someone
could run into, and some are gnarly but rare in practice. It's important to
file both kinds, but prioritize the first kind.

The IR's architecture is now:

1.  C \<-> IR -> Rust
2.  fuzz(IR) -> IR validator -> IR interpreter
3.  mutate(IR) -> IR validator -> IR interpreter

## Conclusion

I've heard people say software architecture is dead because llms can generate
your way out of any hole. To that I'd say, the amount of bugs you have is
proportional to how hard you think about the problem and how well you capture
it. When I had a worse architecture for slate, there were an eye-watering
amount of bugs even when the project had much smaller scope. With the proper
architecture and testing, I can move as fast as I want (at this point, I'm
only really gated by free time) and still ship code without that many bugs,
and my tests make sure I don't ship any more buggy code.
