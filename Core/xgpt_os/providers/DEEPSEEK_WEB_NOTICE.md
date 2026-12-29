# DeepSeek web proof-of-work notice

`deepseek_web_pow.wasm` and the calling convention in `deepseek_web_pow.mjs`
come from the MIT-licensed project
[`xtekky/deepseek4free`](https://github.com/xtekky/deepseek4free), file
`dsk/wasm/sha3_wasm_bg.7b9ca65ddd.wasm`.

MIT License

Copyright (c) 2025 Tekky

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

The rest of `deepseek_web.py` is an independent reimplementation of the
documented HTTP flow (session creation, PoW challenge, SSE completion) using
the project's existing `httpx` dependency.
