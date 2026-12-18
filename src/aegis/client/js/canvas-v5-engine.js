import { fetchRequest } from "./canvas-v5-network.js";
import { loadQuickJS } from "../vendor/quickjs/quickjs.mjs";
import { domBridge } from "./canvas-v5-dom.js";
import { guest } from "./canvas-v5-guest.js";

let module;
export async function execute(doc, source, initial, signal, failed, request, resources, stateWrite, sendMessage, origins) {
  module ??= loadQuickJS().catch((error) => { module = null; throw error; });
  const wasm = await module;
  if (signal.aborted) return null;
  const runtime = wasm.newRuntime();
  runtime.setMemoryLimit(12 * 1024 * 1024);
  runtime.setMaxStackSize(256 * 1024);
  let deadline = 0;
  let calls = 0;
  let busy = false;
  let activeEvent;
  const consumed = new WeakSet();
  runtime.setInterruptHandler(() => performance.now() > deadline);
  const vm = runtime.newContext();
  const listeners = new AbortController();
  const timers = new Map();
  let callback;
  const requests = new Set();
  let closed = false;
  let finishLaunch;
  const launch = new Promise((resolve) => { finishLaunch = resolve; });
  const launchTimeout = setTimeout(() => finishLaunch("failed"), 5000);
  function close() {
    if (closed) return;
    closed = true;
    clearTimeout(launchTimeout);
    finishLaunch("failed");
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

  function dispatch(...message) { return deliver(null, message); }

  function deliver(event, message) {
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
        activeEvent = event;
        let result;
        try {
          using value = vm.unwrapResult(vm.callFunction(callback, vm.undefined, data));
          result = vm.dump(value);
        } finally { activeEvent = null; }
        return typeof result === "string" ? JSON.parse(result) : undefined;
      }, ["fetch", "state", "state-result", "ready"].includes(message[0]) ? 350 : 60);
    } catch (error) {
      close();
      failed(error);
    }
  }

  const dom = domBridge(doc, (event, ...message) => deliver(event, message), listeners.signal, resources, origins.mark);
  let pointer;
  const verified = new WeakSet();
  doc.addEventListener("pointerup", (event) => {
    if (event.isTrusted && event.isPrimary && event.button === 0) {
      pointer = { id: event.pointerId, time: event.timeStamp };
    }
  }, { capture: true, signal: listeners.signal });
  doc.addEventListener("click", (event) => {
    if (event.isTrusted && pointer?.id === event.pointerId &&
        event.timeStamp - pointer.time < 1000 && event.detail > 0) {
      verified.add(event);
    }
    pointer = null;
  }, { capture: true, signal: listeners.signal });
  function messageGesture() {
    const event = activeEvent;
    if (!event?.isTrusted || consumed.has(event) || event.type !== "click") return "none";
    consumed.add(event);
    return verified.has(event) ? "verified" : "uncertain";
  }
  const exchange = vm.newFunction("exchange", (input) => {
    try {
      if (++calls > 1500 || performance.now() > deadline) throw Error("Canvas operation limit exceeded");
      const data = vm.getString(input);
      const large = data.startsWith('["fetch",') || data.startsWith('["state",');
      if (data.length > (large ? 1600000 : 65536)) throw Error("Canvas operation is too large");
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
      } else if (op === "launch") finishLaunch(id);
      else if (op === "state" || op === "send") {
        const full = requests.size >= 8;
        if (op === "send" && full) {
          return vm.newString(JSON.stringify({
            value: { status: "rejected", reason: "too_many_requests" },
          }));
        }
        if (!Number.isSafeInteger(id) || requests.has(id) || full) {
          throw Error("Too many concurrent Canvas requests");
        }
        requests.add(id);
        const settle = (result, error) => {
          requests.delete(id);
          dispatch(op + "-result", id, result, error);
        };
        const result = op === "send" ? sendMessage(flag, messageGesture()) : stateWrite(flag, delay);
        result.then(
          (result) => settle(result, null),
          (error) => settle(null, op === "send" ? "Canvas send failed" : String(error.message).slice(0, 256)),
        );
      }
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
      else value = origins.collect(() => dom(...args));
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
    dispatch("ready", ...initial);
    const outcome = await launch;
    clearTimeout(launchTimeout);
    if (outcome !== "ready") close();
    return { dispatch, close, outcome };
  } catch (error) {
    close();
    throw error;
  }
}
