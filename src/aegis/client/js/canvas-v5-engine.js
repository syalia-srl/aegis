import { fetchRequest } from "./canvas-v5-network.js";
import { loadQuickJS } from "../vendor/quickjs/quickjs.mjs";
import { domBridge } from "./canvas-v5-dom.js";
import { guest } from "./canvas-v5-guest.js";

let module;
export async function execute(doc, source, initial, signal, failed, request, resources) {
  module ??= loadQuickJS().catch((error) => { module = null; throw error; });
  const wasm = await module;
  if (signal.aborted) return null;
  const runtime = wasm.newRuntime();
  runtime.setMemoryLimit(12 * 1024 * 1024);
  runtime.setMaxStackSize(256 * 1024);
  let deadline = 0;
  let calls = 0;
  let busy = false;
  runtime.setInterruptHandler(() => performance.now() > deadline);
  const vm = runtime.newContext();
  const listeners = new AbortController();
  const timers = new Map();
  let callback;
  const requests = new Set();
  let closed = false;
  function close() {
    if (closed) return;
    closed = true;
    signal.removeEventListener("abort", close);
    listeners.abort();
    for (const timer of timers.values()) clearTimeout(timer);
    timers.clear();
    callback?.dispose();
    vm.dispose();
    runtime.dispose();
  }
  signal.addEventListener("abort", close, { once: true });

  function run(fn, time = 60) {
    deadline = performance.now() + time;
    calls = 0;
    busy = true;
    try {
      const value = fn();
      const jobs = runtime.executePendingJobs(100);
      if (jobs.error) vm.unwrapResult(jobs);
      if (jobs.value >= 100 && runtime.hasPendingJob()) throw Error("Canvas job limit exceeded");
      return value;
    } finally { busy = false; }
  }

  function dispatch(...message) {
    if (closed) return;
    if (busy) {
      // DOM mutations can synchronously trigger native events. Deliver once
      // the VM is available, without synchronous gesture authority.
      if (timers.size < 64) {
        const key = Symbol();
        timers.set(key, setTimeout(() => {
          timers.delete(key);
          if (message[0] === "event") message[3].isTrusted = false;
          dispatch(...message);
        }, 16));
      }
      return;
    }
    try {
      return run(() => {
        using data = vm.newString(JSON.stringify(message));
        using value = vm.unwrapResult(vm.callFunction(callback, vm.undefined, data));
        const result = vm.dump(value);
        return typeof result === "string" ? JSON.parse(result) : undefined;
      }, message[0] === "fetch" ? 350 : 60);
    } catch (error) {
      close();
      failed(error);
    }
  }

  const dom = domBridge(doc, dispatch, listeners.signal, resources);
  const exchange = vm.newFunction("exchange", (input) => {
    try {
      if (++calls > 1500 || performance.now() > deadline) throw Error("Canvas operation limit exceeded");
      const data = vm.getString(input);
      if (data.length > 65536 && (!data.startsWith('["fetch",') || data.length > 1600000)) throw Error("Canvas operation is too large");
      const args = JSON.parse(data);
      const [op, id, flag, delay] = args;
      let value;
      if (op === "timer") {
        if (timers.size >= 64) throw Error("Canvas timer limit exceeded");
        const ms = Math.max(16, Math.min(2147483647, delay));
        const tick = () => {
          if (flag) timers.set(id, setTimeout(tick, ms));
          else timers.delete(id);
          dispatch("timer", id);
        };
        timers.set(id, setTimeout(tick, ms));
      } else if (op === "cancelTimer") {
        clearTimeout(timers.get(id));
        timers.delete(id);
      } else if (op === "send") value = { status: "rejected", reason: "unavailable" };
      else if (op === "state") throw Error("Canvas shared state is unavailable");
      else if (op === "fetch") {
        if (!Number.isSafeInteger(id) || requests.has(id) || requests.size >= 3) {
          throw Error("Too many concurrent Canvas fetches");
        }
        const payload = fetchRequest(flag, delay);
        requests.add(id);
        const settle = (result, error) => {
          requests.delete(id);
          dispatch("fetch", id, result, error);
        };
        request(payload).then(
          (result) => {
            if (result.body_base64.length > 4 * Math.ceil(256 * 1024 / 3)) {
              settle(null, "Canvas fetch response exceeds the guest byte limit");
            } else settle(result, null);
          },
          (error) => settle(null, String(error.message).slice(0, 256)),
        );
      }
      else value = dom(...args);
      const result = JSON.stringify({ value });
      if (result.length > 65536) throw Error("Canvas result is too large");
      return vm.newString(result);
    } catch (error) {
      return vm.newString(JSON.stringify({ error: String(error.message).slice(0, 256) }));
    }
  });

  try {
    try {
      vm.setProp(vm.global, "__canvasExchange", exchange);
    } finally { exchange.dispose(); }
    callback = run(() => vm.unwrapResult(vm.evalCode(
      `((bridge) => { delete globalThis.__canvasExchange; return (${guest.toString()})(bridge); })(__canvasExchange)`,
      "canvas-host.js",
    )), 200);
    run(() => {
      using result = vm.unwrapResult(vm.evalCode(source, "artifact.js", { type: "global" }));
    }, 200);
    if (dispatch("ready", ...initial)?.incompatible) throw Error("Canvas state is incompatible");
    return { dispatch, close };
  } catch (error) {
    close();
    throw error;
  }
}
