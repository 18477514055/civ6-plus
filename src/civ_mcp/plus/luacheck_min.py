# -*- coding: utf-8 -*-
"""极简 Lua 静态检查：字符串/注释/括号配平 + block 关键字配平。

不是完整解析器，但足以抓住代码生成器的常见错误（引号没闭合、end 少了、
括号不配对）。游戏内的最终证据仍然是 Lua.log。
"""
import sys
import pathlib

BLOCK_OPEN = {"function", "if", "for", "while", "do"}
BLOCK_CLOSE = {"end"}
# if/for/while 自带一个 end；do 单独出现也算一个 block（for ... do 里 do 已含在 for 内）
NEEDS_END = {"function", "if", "for", "while", "do"}


def check(path: pathlib.Path):
    src = path.read_text(encoding="utf-8-sig")
    i, n = 0, len(src)
    line = 1
    stack = []          # (char, line)
    errors = []
    block_depth = 0
    block_stack = []

    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
            continue

        # 注释
        if src.startswith("--[[", i):
            j = src.find("]]", i + 4)
            if j < 0:
                errors.append(f"L{line}: 未闭合的块注释 --[[")
                break
            line += src.count("\n", i, j)
            i = j + 2
            continue
        if src.startswith("--", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue

        # 字符串
        if c in "\"'":
            quote = c
            start_line = line
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                if src[i] == "\n":
                    line += 1
                    errors.append(f"L{start_line}: 字符串跨行未闭合 ({quote})")
                    break
                i += 1
            else:
                errors.append(f"L{start_line}: 字符串未闭合 ({quote})")
            continue

        if c == "[" and src.startswith("[[", i):
            j = src.find("]]", i + 2)
            if j < 0:
                errors.append(f"L{line}: 未闭合的长字符串 [[")
                break
            line += src.count("\n", i, j)
            i = j + 2
            continue

        if c in "([{":
            stack.append((c, line))
        elif c in ")]}":
            pairs = {")": "(", "]": "[", "}": "{"}
            if not stack:
                errors.append(f"L{line}: 多余的 {c}")
            elif stack[-1][0] != pairs[c]:
                errors.append(f"L{line}: {c} 与 L{stack[-1][1]} 的 {stack[-1][0]} 不匹配")
                stack.pop()
            else:
                stack.pop()

        # 标识符
        if c.isalpha() or c == "_":
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            word = src[i:j]
            if word in NEEDS_END:
                # `for ... do` / `while ... do` 里的 do 不额外计数
                if word != "do" or not block_stack or block_stack[-1] not in ("for", "while"):
                    block_depth += 1
                    block_stack.append(word)
            elif word in BLOCK_CLOSE:
                block_depth -= 1
                if block_stack:
                    block_stack.pop()
                if block_depth < 0:
                    errors.append(f"L{line}: 多余的 end")
                    block_depth = 0
            i = j
            continue

        i += 1

    for ch, ln in stack:
        errors.append(f"L{ln}: 未闭合的 {ch}")
    if block_depth != 0:
        errors.append(f"block 未闭合：还剩 {block_depth} 个 end（栈：{block_stack}）")

    return errors


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    bad = 0
    for arg in sys.argv[1:]:
        p = pathlib.Path(arg)
        errs = check(p)
        print(f"--- {p}")
        if errs:
            bad += 1
            for e in errs:
                print("   ", e)
        else:
            print("    OK（括号/字符串/block 均配平）")
    sys.exit(1 if bad else 0)
