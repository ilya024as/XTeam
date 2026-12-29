// DeepSeek proof-of-work solver.
//
// Runs the MIT-licensed WASM from https://github.com/xtekky/deepseek4free in
// Node's built-in WASI runtime. The Python `wasmtime` wheel does not load on
// Termux/Android ("android-aarch64/_libwasmtime.so" is not shipped), while Node
// is already a hard dependency of the development environment.
//
// Contract: one JSON challenge object on stdin, and the base64-encoded
// response JSON on stdout. No secrets are read or written here.
import { readFileSync } from 'node:fs';
import { WASI } from 'node:wasi';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));

let raw = '';
for await (const chunk of process.stdin) raw += chunk;
let challenge;
try {
  challenge = JSON.parse(raw);
} catch {
  console.error('invalid challenge json');
  process.exit(2);
}
for (const key of ['algorithm', 'challenge', 'salt', 'difficulty', 'expire_at', 'signature', 'target_path']) {
  if (challenge[key] === undefined || challenge[key] === null) {
    console.error(`missing challenge field: ${key}`);
    process.exit(2);
  }
}

const wasi = new WASI({ version: 'preview1', args: [], env: {} });
const bytes = readFileSync(join(here, 'deepseek_web_pow.wasm'));
const module = await WebAssembly.compile(bytes);
const instance = await WebAssembly.instantiate(module, wasi.getImportObject());
wasi.initialize(instance);
const ex = instance.exports;
const memory = ex.memory;
const encoder = new TextEncoder();

function write(text) {
  const encoded = encoder.encode(text);
  const ptr = ex.__wbindgen_export_0(encoded.length, 1);
  new Uint8Array(memory.buffer, ptr, encoded.length).set(encoded);
  return [ptr, encoded.length];
}

const prefix = `${challenge.salt}_${challenge.expire_at}_`;
const [challengePtr, challengeLen] = write(String(challenge.challenge));
const [prefixPtr, prefixLen] = write(prefix);
const retptr = ex.__wbindgen_add_to_stack_pointer(-16);
let status;
let value;
try {
  ex.wasm_solve(
    retptr,
    challengePtr,
    challengeLen,
    prefixPtr,
    prefixLen,
    Number(challenge.difficulty),
  );
  const view = new DataView(memory.buffer);
  status = view.getInt32(retptr, true);
  value = view.getFloat64(retptr + 8, true);
} finally {
  ex.__wbindgen_add_to_stack_pointer(16);
}

if (!status) {
  console.error('no proof-of-work solution found');
  process.exit(3);
}

const result = {
  algorithm: challenge.algorithm,
  challenge: challenge.challenge,
  salt: challenge.salt,
  answer: Math.trunc(value),
  signature: challenge.signature,
  target_path: challenge.target_path,
};
process.stdout.write(Buffer.from(JSON.stringify(result), 'utf8').toString('base64'));
