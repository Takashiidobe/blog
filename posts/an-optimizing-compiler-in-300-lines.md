---
title: "An Optimizing Compiler in 300 Lines"
date: 2026-12-08T22:33:32-05:00
draft: false
---

How many lines of code does it take to write an optimizing compiler? For
something industrial strength like clang, apparently a few million lines of
code. What if I said you can write an optimizing compiler in 300 lines of code?

Lets get into it: the language itself isn't much more than a fancy calculator.
We'll use sexprs here (to make the language easy to parse).

By the end we'll get something like:

```sh
$ cargo r -q -- '(+ (* (Var 4) 3) (* (Var 4) 5))' --dump-passes --dump-asm
input:           (Add (Mul (Var 4) (Const 3)) (Mul (Var 4) (Const 5)))
const-fold:      (Add (Mul (Var 4) (Const 3)) (Mul (Var 4) (Const 5)))
algebra:         (Mul (Var 4) (Const 8))
strength-reduce: (Shl (Var 4) 3)
asm:
  0000: push rbx
  0001: mov rcx,4
  000b: shl rcx,3
  000f: mov rax,rcx
  0012: pop rbx
  0013: ret
```

And get a fully executable x86_64 (sorry acorn fans)

Let's fetch the dependencies first:

```toml
[dependencies]
egglog = "3.0.0"
iced-x86 = { version = "1.22.0", features = ["code_asm"] }
object = { version = "0.41.1", features = ["write"] }
```

We'll use iced-x86 to emit x86_64 asm, object to make an elf executable, and
egglog will be our optimization engine, the focus of this post. I'll blaze
through the actual language, codegen, etc cause it's not as interesting, and
we'll focus on the rewrite rules themselves.

## The Language

The language will be simple, the spec is just this, a classic arithmetic
single-expr calculator.

```rust
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BinOp {
    Add,
    Sub,
    Mul,
    Div,
    Mod,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Expr {
    Const(i64),
    Var(i64),
    Neg(Box<Expr>),
    Bin(BinOp, Box<Expr>, Box<Expr>),
    Shl(Box<Expr>, i64),
    Sar(Box<Expr>, i64),
    Shr(Box<Expr>, i64),
}
```

One interesting thing: We have `Const(i64)` and `Var(i64)`. We could have our
entire language only have Consts, but that means that any optimizer we write
will see that any expression is const (because this calculates arithmetic, so
everything is technically const evaluatable) and then just replace any
expression with its result. We need a node that blocks optimizations, and I
didn't want to make the language take input from the cli, so `Var` simplifies
the language a lot.

Another interesting thing: there's Shl (Shift left), Sar (Shift arithmetic
right) and Shr (shift right). These are for optimizing the arithmetic ops since
we can express many mathematical operations as shifts, which makes our code run
faster, so we need nodes to express them, even if users will only provide
arithmetic ops.

The parser itself is pretty classic:

```rust
impl std::fmt::Display for Expr {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Expr::Const(n) => write!(f, "(Const {n})"),
            Expr::Var(n) => write!(f, "(Var {n})"),
            Expr::Neg(x) => write!(f, "(Neg {x})"),
            Expr::Shl(x, s) => write!(f, "(Shl {x} {s})"),
            Expr::Sar(x, s) => write!(f, "(Sar {x} {s})"),
            Expr::Shr(x, s) => write!(f, "(Shr {x} {s})"),
            Expr::Bin(op, a, b) => {
                let name = match op {
                    BinOp::Add => "Add",
                    BinOp::Sub => "Sub",
                    BinOp::Mul => "Mul",
                    BinOp::Div => "Div",
                    BinOp::Mod => "Mod",
                };
                write!(f, "({name} {a} {b})")
            }
        }
    }
}

pub struct Parser {
    tokens: Vec<String>,
    pos: usize,
}

impl Parser {
    pub fn new(src: &str) -> Self {
        let mut tokens = Vec::new();
        let mut cur = String::new();
        for ch in src.chars() {
            match ch {
                '(' | ')' => {
                    if !cur.is_empty() {
                        tokens.push(std::mem::take(&mut cur));
                    }
                    tokens.push(ch.to_string());
                }
                c if c.is_whitespace() && !cur.is_empty() => tokens.push(std::mem::take(&mut cur)),
                c if !c.is_whitespace() => cur.push(c),
                _ => {}
            }
        }
        if !cur.is_empty() {
            tokens.push(cur);
        }
        Self { tokens, pos: 0 }
    }

    pub fn parse(mut self) -> Result<Expr, String> {
        let expr = self.parse_sexpr()?;
        if self.pos != self.tokens.len() {
            return Err(format!(
                "unexpected trailing tokens: {:?}",
                &self.tokens[self.pos..]
            ));
        }
        Ok(expr)
    }

    fn next(&mut self) -> Result<&str, String> {
        let tok = self.tokens.get(self.pos).ok_or("unexpected end of input")?;
        self.pos += 1;
        Ok(tok)
    }

    fn peek(&self) -> Option<&str> {
        self.tokens.get(self.pos).map(String::as_str)
    }

    fn expect(&mut self, expected: &str) -> Result<(), String> {
        let tok = self.next()?;
        if tok != expected {
            return Err(format!("expected '{expected}', got '{tok}'"));
        }
        Ok(())
    }

    fn parse_sexpr(&mut self) -> Result<Expr, String> {
        let head = self.next()?.to_string();
        if head != "(" {
            return Ok(Expr::Const(
                head.parse().map_err(|_| format!("bad atom '{head}'"))?,
            ));
        }

        let op = self.next()?.to_string();
        let expr = match op.as_str() {
            "Const" => Expr::Const(
                self.next()?
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?,
            ),
            "Var" | "var" => Expr::Var(
                self.next()?
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?,
            ),
            "Neg" => Expr::Neg(Box::new(self.parse_sexpr()?)),
            "Shl" => {
                let x = self.parse_sexpr()?;
                let s = self
                    .next()?
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?;
                Expr::Shl(Box::new(x), s)
            }
            "Sar" => {
                let x = self.parse_sexpr()?;
                let s = self
                    .next()?
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?;
                Expr::Sar(Box::new(x), s)
            }
            "Shr" => {
                let x = self.parse_sexpr()?;
                let s = self
                    .next()?
                    .parse()
                    .map_err(|e: std::num::ParseIntError| e.to_string())?;
                Expr::Shr(Box::new(x), s)
            }
            "+" | "-" => {
                let a = self.parse_sexpr()?;
                if self.peek() == Some(")") {
                    if op == "+" { a } else { Expr::Neg(Box::new(a)) }
                } else {
                    let b = self.parse_sexpr()?;
                    let bin = if op == "+" { BinOp::Add } else { BinOp::Sub };
                    Expr::Bin(bin, Box::new(a), Box::new(b))
                }
            }
            "*" | "/" | "%" | "Add" | "Sub" | "Mul" | "Div" | "Mod" => {
                let a = self.parse_sexpr()?;
                let b = self.parse_sexpr()?;
                let bin = match op.as_str() {
                    "Add" => BinOp::Add,
                    "Sub" => BinOp::Sub,
                    "*" | "Mul" => BinOp::Mul,
                    "/" | "Div" => BinOp::Div,
                    "%" | "Mod" => BinOp::Mod,
                    _ => unreachable!(),
                };
                Expr::Bin(bin, Box::new(a), Box::new(b))
            }
            _ => return Err(format!("unknown operator '{op}'")),
        };

        self.expect(")")?;
        Ok(expr)
    }
}
```

## Optimization

Once we parse the language itself, we want to be able to do optimizations on it.

We'll have three phases:

1. constant folding
2. algebraic equality finding
3. strength reductions

```rust
use egglog::{CommandOutput, EGraph};

use crate::parser::{Expr, Parser};

const RULES: &str = include_str!("rules.egg");

pub const PASSES: [(&str, &str); 3] = [
    ("const-fold", "(run-schedule (saturate const-fold))"),
    ("algebra", "(run-schedule (repeat 3 (seq algebra const-fold)))"),
    ("strength-reduce", "(run-schedule (saturate strength-reduce))"),
];

pub struct Optimizer {
    egraph: EGraph,
}

impl Optimizer {
    pub fn new(expr: &Expr) -> Result<Self, String> {
        let mut egraph = EGraph::default();
        egraph
            .parse_and_run_program(None, &format!("{RULES}\n(let root {expr})"))
            .map_err(|e| e.to_string())?;
        Ok(Self { egraph })
    }

    pub fn run_pass(&mut self, schedule: &str) -> Result<Expr, String> {
        let outputs = self
            .egraph
            .parse_and_run_program(None, &format!("{schedule}\n(extract root)"))
            .map_err(|e| e.to_string())?;

        let extracted = outputs
            .into_iter()
            .find_map(|out| match out {
                CommandOutput::ExtractBest(dag, _, id) => Some(dag.to_string(id)),
                _ => None,
            })
            .ok_or("egglog did not return an extracted term")?;

        Parser::new(&extracted).parse()
    }
}
```

Since I haven't shown you the rules yet, this is just dummy code, but we'll get
into it again later after I show the codegen part.

## Emitting asm and a binary

Next up is emitting asm itself: we need a way to turn our parsed language into
asm:

```rust
use iced_x86::code_asm::*;
use iced_x86::{Decoder, DecoderOptions, Formatter, IntelFormatter};

use crate::parser::{BinOp, Expr};

const SCRATCH: [AsmRegister64; 5] = [rcx, r8, r9, r10, r11];

pub struct Codegen {
    a: CodeAssembler,
    live: Vec<AsmRegister64>,
}

impl Codegen {
    pub fn new() -> Result<Self, IcedError> {
        Ok(Self {
            a: CodeAssembler::new(64)?,
            live: Vec::new(),
        })
    }

    pub fn disassemble(code: &[u8]) -> String {
        let mut out = String::new();
        let mut fmt = IntelFormatter::new();
        let mut decoder = Decoder::with_ip(64, code, 0, DecoderOptions::NONE);
        let mut instr = iced_x86::Instruction::default();
        while decoder.can_decode() {
            decoder.decode_out(&mut instr);
            let mut text = String::new();
            fmt.format(&instr, &mut text);
            out.push_str(&format!("  {:04x}: {text}\n", instr.ip()));
        }
        out
    }

    pub fn compile(mut self, expr: &Expr) -> Result<Vec<u8>, IcedError> {
        self.a.push(rbx)?;
        let res = self.emit(expr)?;
        self.a.mov(rax, res)?;
        self.a.pop(rbx)?;
        self.a.ret()?;
        self.a.assemble(0)
    }

    fn alloc(&mut self) -> Option<AsmRegister64> {
        let reg = SCRATCH.iter().copied().find(|r| !self.live.contains(r))?;
        self.live.push(reg);
        Some(reg)
    }

    fn emit(&mut self, expr: &Expr) -> Result<AsmRegister64, IcedError> {
        match expr {
            Expr::Const(n) | Expr::Var(n) => {
                let dst = self.alloc().unwrap();
                self.a.mov(dst, *n)?;
                Ok(dst)
            }
            Expr::Neg(x) => {
                let r = self.emit(x)?;
                self.a.neg(r)?;
                Ok(r)
            }
            Expr::Shl(x, s) => {
                let r = self.emit(x)?;
                if *s != 0 {
                    self.a.shl(r, *s as u32)?;
                }
                Ok(r)
            }
            Expr::Sar(x, s) => {
                let r = self.emit(x)?;
                if *s != 0 {
                    self.a.sar(r, *s as u32)?;
                }
                Ok(r)
            }
            Expr::Shr(x, s) => {
                let r = self.emit(x)?;
                if *s != 0 {
                    self.a.shr(r, *s as u32)?;
                }
                Ok(r)
            }
            Expr::Bin(op, lhs, rhs) => {
                let lhs_reg = self.emit(lhs)?;
                let spilled = self.live.len() == SCRATCH.len();
                if spilled {
                    self.a.push(lhs_reg)?;
                    self.live.retain(|&r| r != lhs_reg);
                }
                let rhs_reg = self.emit(rhs)?;
                let dst = if spilled {
                    self.a.pop(rbx)?;
                    rbx
                } else {
                    lhs_reg
                };

                match op {
                    BinOp::Add => self.a.add(dst, rhs_reg)?,
                    BinOp::Sub => self.a.sub(dst, rhs_reg)?,
                    BinOp::Mul => self.a.imul_2(dst, rhs_reg)?,
                    BinOp::Div | BinOp::Mod => {
                        self.a.mov(rax, dst)?;
                        self.a.cqo()?;
                        self.a.idiv(rhs_reg)?;
                        self.a.mov(dst, if *op == BinOp::Div { rax } else { rdx })?;
                    }
                }

                if spilled {
                    self.a.mov(rhs_reg, rbx)?;
                    Ok(rhs_reg)
                } else {
                    self.live.retain(|&r| r != rhs_reg);
                    Ok(dst)
                }
            }
        }
    }
}
```

Afterwards, we can turn this into a binary in our emitter:

```rust
use std::fs;
use std::path::PathBuf;
use std::process::Command;

use object::write::{Object, StandardSection, Symbol, SymbolSection};
use object::{Architecture, BinaryFormat, Endianness, SymbolFlags, SymbolKind, SymbolScope};

pub struct Emitter {
    out_bin: PathBuf,
    keep_obj: bool,
}

impl Emitter {
    pub fn new(out_bin: PathBuf, keep_obj: bool) -> Self {
        Self { out_bin, keep_obj }
    }

    pub fn emit(&self, code: &[u8]) -> Result<(), String> {
        let mut obj = Object::new(BinaryFormat::Elf, Architecture::X86_64, Endianness::Little);
        let text = obj.section_id(StandardSection::Text);
        let offset = obj.append_section_data(text, code, 16);

        obj.add_symbol(Symbol {
            name: b"main".to_vec(),
            value: offset,
            size: code.len() as u64,
            kind: SymbolKind::Text,
            scope: SymbolScope::Linkage,
            weak: false,
            section: SymbolSection::Section(text),
            flags: SymbolFlags::None,
        });

        let obj_path = self.out_bin.with_extension("o");
        let elf_bytes = obj.write().map_err(|e| e.to_string())?;
        fs::write(&obj_path, elf_bytes).map_err(|e| e.to_string())?;

        let status = Command::new("cc")
            .arg(&obj_path)
            .arg("-o")
            .arg(&self.out_bin)
            .status()
            .map_err(|e| format!("failed to run cc: {e}"))?;

        if !self.keep_obj {
            let _ = fs::remove_file(&obj_path);
        }

        if !status.success() {
            return Err(format!("cc failed with status {status}"));
        }
        Ok(())
    }
}
```

And then finally, tying everything together, main.rs:

```rust
mod codegen;
mod emit;
mod opt;
mod parser;

use std::path::PathBuf;
use std::process;

fn main() {
    if let Err(e) = run() {
        eprintln!("error: {e}");
        process::exit(1);
    }
}

fn run() -> Result<(), String> {
    let mut args = std::env::args().skip(1);
    let mut expr_src: Option<String> = None;
    let mut out_path = PathBuf::from("a.out");
    let mut dump_passes = false;
    let mut dump_asm = false;
    let mut keep_obj = false;

    while let Some(arg) = args.next() {
        match arg.as_str() {
            "-o" => out_path = PathBuf::from(args.next().ok_or("missing path after -o")?),
            "--dump-passes" => dump_passes = true,
            "--dump-asm" => dump_asm = true,
            "--keep-obj" => keep_obj = true,
            "-h" | "--help" => {
                println!(
                    "usage: eggdog '<expr>' [-o <bin>] [--dump-passes] [--dump-asm] [--keep-obj]\n\
                     examples:\n  eggdog '(+ (* (var 5) 8) (+ 2 3))' --dump-passes --dump-asm -o out"
                );
                return Ok(());
            }
            s if expr_src.is_none() => expr_src = Some(s.to_string()),
            other => return Err(format!("unexpected argument '{other}'")),
        }
    }

    let src = expr_src.ok_or("missing expression (try --help)")?;
    let mut expr = parser::Parser::new(&src).parse()?;
    if dump_passes {
        println!("input:           {expr}");
    }

    let mut optimizer = opt::Optimizer::new(&expr)?;
    for (name, sched) in opt::PASSES {
        expr = optimizer.run_pass(sched)?;
        if dump_passes {
            println!("{:<16} {expr}", format!("{name}:"));
        }
    }

    let code = codegen::Codegen::new()
        .and_then(|cg| cg.compile(&expr))
        .map_err(|e| e.to_string())?;
    if dump_asm {
        print!("asm:\n{}", codegen::Codegen::disassemble(&code));
    }
    emit::Emitter::new(out_path, keep_obj).emit(&code)?;
    Ok(())
}
```

(This is around 380 loc, so its not quite 300 but I truncate the line count for
better blog post titles).

## Optimizations

Now that we're here, it's time to describe what egglog actually does. Egglog is
an optimizer that works for equality graphs. It's somewhat prolog-esque; you
write declarative rules, submit them to the rule engine, and egglog will provide
you back an "optimized" program, contingent on the rules you provided it.

### The Cost of Everything

So first of all, we need to define some baseline rules about how expensive
certain operations are:

```
(datatype Expr
  (Const i64 :cost 1)
  (Var i64 :cost 1)
  (Neg Expr :cost 1)
  (Add Expr Expr :cost 1)
  (Sub Expr Expr :cost 1)
  (Mul Expr Expr :cost 5)
  (Div Expr Expr :cost 50)
  (Mod Expr Expr :cost 50)
  (Shl Expr i64 :cost 1)
  (Sar Expr i64 :cost 1)
  (Shr Expr i64 :cost 1))
```

Note every operation costs about the same except for multiplication, division
and mod. Given that we're targeting a real machine, we just want to line these
up to how expensive each op is on the hardware. For simplicity's sake we just
add a huge penalty to div and mod since we want to optimize that away if
possible.

Mul has some penalty, but not too much. Imagine we set Mul's cost to be 50 as
well. Then some sequence of adds or arithmetic ops that have a cost of 50 (say
50 adds) would still be "equivalent" to the optimizer. That's not great because
it's unlikely that that would be cheaper to run on our computer, so we want to
pick some numbers that roughly correspond to the target machine we lower to. If
we found that we didn't like the codegen, we could change these numbers around
too, and the optimizer will find different lowerings of the same expression in
its cost model.

### Constant Folding

Next up is constant folding, some simple optimizations:

```
; --- Pass 1: Constant Folding ---
(ruleset const-fold)
(rewrite (Add (Const a) (Const b)) (Const (+ a b)) :ruleset const-fold)
(rewrite (Sub (Const a) (Const b)) (Const (- a b)) :ruleset const-fold)
(rewrite (Mul (Const a) (Const b)) (Const (* a b)) :ruleset const-fold)
(rewrite (Div (Const a) (Const b)) (Const (/ a b)) :when ((!= b 0)) :ruleset const-fold)
(rewrite (Mod (Const a) (Const b)) (Const (% a b)) :when ((!= b 0)) :ruleset const-fold)
(rewrite (Neg (Const a)) (Const (- 0 a)) :ruleset const-fold)
(rewrite (Shl (Const a) s) (Const (<< a s)) :when ((>= s 0) (< s 64)) :ruleset const-fold)
(rewrite (Sar (Const a) s) (Const (>> a s)) :when ((>= s 0) (< s 64)) :ruleset const-fold)
(rewrite (Shr (Const a) s) (Const (>> a s)) :when ((>= a 0) (>= s 0) (< s 64)) :ruleset const-fold)
```

Going through them one by one: a + b, a - b, a \* b, a / b, a % b are folded
through. Since you can't fold division by zero, there's a when clause for both
div and rem making sure this isn't done at const time. Pretty straightforward.

There's another rule for -a turning into 0 - a (this helps find more
optimizations) and then some optimizations for applying shifts, similar to the
arithmetic ops.

Since these only work on consts, these leave vars alone, which we'll see being
useful at the end of the post.

### Algebraic simplifications

Next are some classic algebraic identities from school:

```
; --- Pass 2: Algebraic Simplification ---
(ruleset algebra)
(rewrite (Add x (Const 0)) x :ruleset algebra)
(rewrite (Add (Const 0) x) x :ruleset algebra)
(rewrite (Sub x (Const 0)) x :ruleset algebra)
(rewrite (Sub x x) (Const 0) :ruleset algebra)
(rewrite (Sub (Const 0) x) (Neg x) :ruleset algebra)
(rewrite (Mul x (Const 1)) x :ruleset algebra)
(rewrite (Mul (Const 1) x) x :ruleset algebra)
(rewrite (Mul x (Const 0)) (Const 0) :ruleset algebra)
(rewrite (Mul (Const 0) x) (Const 0) :ruleset algebra)
(rewrite (Div x (Const 1)) x :ruleset algebra)
(rewrite (Div x (Const -1)) (Neg x) :ruleset algebra)
(rewrite (Div (Const 0) x) (Const 0) :ruleset algebra)
(rewrite (Mod x (Const 1)) (Const 0) :ruleset algebra)
(rewrite (Mod x (Const -1)) (Const 0) :ruleset algebra)
(rewrite (Mod (Const 0) x) (Const 0) :ruleset algebra)
(rewrite (Neg (Neg x)) x :ruleset algebra)
(rewrite (Neg (Sub a b)) (Sub b a) :ruleset algebra)
(rewrite (Sub (Add x y) y) x :ruleset algebra)
(rewrite (Add (Sub x y) y) x :ruleset algebra)
(rewrite (Add (Mul x a) (Mul x b)) (Mul x (Add a b)) :ruleset algebra)
```

The first rules you'll notice is:

```
x + 0 -> x
0 + x -> x

x * 1 -> x
1 * x -> x
x * 0 -> 0
0 * x -> 0
```

Generally most compilers have "canonicalization" passes, where for commutative
operations, they'll swap them to some "blessed" order. For addition and
division, that's commonly putting a variable onto the left side and the constant
on the right side. If we did that,

It would no longer be possible for the constant to be on the left side, so the
only rules to write would be the three:

```
x + 0 -> x
x * 1 -> x
x * 0 -> 0
```

For a large amount of rules, canonicalization is generally worth it; for any R
rules of N-ary ops, we'd need R \* N ways to write the same formula. If you
spend one canonicalization pass, you get spend N canonicalization passes, and
then run the R rules, so the formula would be R + N.

These passes are useful, but sadly they do drop the need to write the mirrored
rules, because algebraic simplification can recreate the pattern of consts on
the left for add or mul. We could do (canonicalization (rule)... ) over and over
again, but for blogware, it's generally easier to just handle the mirrors since
we have so few rules.

```
; Canonicalize passes
(rewrite (Add (Const a) x) (Add x (Const a)) :ruleset algebra)
(rewrite (Mul (Const a) x) (Mul x (Const a)) :ruleset algebra)
(rewrite (Add (Add x (Const a)) (Const b)) (Add x (Const (+ a b))) :ruleset algebra)
(rewrite (Mul (Mul x (Const a)) (Const b)) (Mul x (Const (* a b))) :ruleset algebra)
```

### Strength Reductions

Finally come the strength reductions. Since addition and subtraction are covered
by identities and constant folding, these are only for mul/div and are a bit
trickier, so I'll go through them one by one.

Multiplication by power of 2:

```
(rewrite (Mul x (Const c)) (Shl x (log2 c))
  :when ((> c 1) (= (& c (- c 1)) 0))
  :ruleset strength-reduce)
```

In this case, say `x * 8`, we can swap it to `x << 3` by taking the `log2` of
the constant, as long as the `log2` is a whole number. Note that this is worse
than the identity rule `x * 1 -> x`, so we only pick this rule when `c` is
greater than 1.

Multiplication by `2^k + 1` and `2^k - 1`:

```
(rewrite (Mul x (Const c)) (Add (Shl x (log2 (- c 1))) x)
  :when ((> c 2) (= (& (- c 1) (- c 2)) 0))
  :ruleset strength-reduce)
```

It's also useful to exploit this for constants that are close to a power of 2,
since we can just add or subtract a 1, and turn this into two shifts instead.

For example: `x * 9` -> `x << 3 + x`

The subtraction side:

```
(rewrite (Mul x (Const c)) (Sub (Shl x (log2 (+ c 1))) x)
  :when ((> c 3) (= (& (+ c 1) c) 0))
  :ruleset strength-reduce)
```

For example: `x * 7` -> `x << 3 - x`

Division by power of 2:

```
(rewrite (Div x (Const d))
  (Sar (Add x (Shr (Sar x 31) (- 64 (log2 d)))) (log2 d))
  :when ((> d 1) (= (& d (- d 1)) 0))
```

You can also divide by a power of two, which turns into a shift right, similar
idea as the multiplication, except the constant must be greater than 1 for a
different reason, division by zero.

`x / 4` -> `x >> 2`

Same rule for mod since its division, except fetching the remainder:

```
(rewrite (Mod x (Const d)) (Sub x (Shl (Div x (Const d)) (log2 d)))
  :when ((> d 1) (= (& d (- d 1)) 0))
  :ruleset strength-reduce)
```

#### Division to Multiplication

The last strength reduction is the best for last, turning division by constant
into multiplication:

So division by signed constant has this rule:

```
(rewrite (Div x (Const d))
  (Sub (Sar (Mul x (Const (+ (/ (<< 1 (+ 32 (log2 d))) d) 1))) (+ 32 (log2 d)))
       (Sar x 31))
  :when ((> d 2) (< d 1073741824) (!= (& d (- d 1)) 0))
  :ruleset strength-reduce)
```

In C that would look like:

```c
int s = floor(log2(d));
int M = 1 << (32 + s) / d + 1
((x * M) >> (32 + s)) - (x >> 31);
```

In our case, this is only for 30-bit wide integers (since this formula requires
roughly double the bitwidth) so it won't fire if you pass a constant that's too
large (our numbers are all i64).

However, with this simplification, we can turn Division (cost 50) into a
multiplication, and a sequence of shifts. Pretty nifty.

## In Sum

An optimizing compiler doesn't need millions of lines of code. You can probably
even get started with an optimizing compiler for your language in a couple
hundred lines of code. If you want to target say autovectorization, lea, other
rules, this might take extra code, but it's fairly bounded and egglog keeps your
rules declarative and thus easier to understand.
