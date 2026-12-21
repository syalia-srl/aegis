// The trusted editor writes before returning from an input event, including
// the interval before autosave. Origin storage supplies the server/profile
// boundary. A record lock keeps simultaneous tabs on independent drafts.
const namespace = "aegis.canvas-draft.v1:";
const generationKey = namespace + "generation";
const epochKey = namespace + "epoch";

export function clearCanvasDrafts() {
  let removed = false;
  try {
    // Fence open editors before deleting drafts, even if the write below fails.
    localStorage.removeItem(epochKey);
    // At quota, deleting drafts can make room for the first generation key.
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith(namespace) && key !== generationKey) localStorage.removeItem(key);
    }
    removed = true;
  } catch {
    // Still try to invalidate anything the device store could not delete.
  }
  try {
    const previous = Number(localStorage.getItem(generationKey)) || 0;
    localStorage.setItem(generationKey, String(Math.max(Date.now(), previous + 1)));
    return removed;
  } catch {
    return false;
  }
}

export class CanvasDraft {
  constructor(scope, id) {
    this.prefix = namespace + JSON.stringify(scope) + ":";
    this.key = this.prefix + id;
    this.destinationKey = this.prefix + "destination";
    try {
      this.generation = localStorage.getItem(generationKey);
      let epoch = localStorage.getItem(epochKey);
      if (epoch === null) {
        epoch = id;
        localStorage.setItem(epochKey, epoch);
      }
      this.epoch = epoch;
    } catch {
      // The editor can still publish online and offer a copy on failure.
    }
  }

  canWrite() {
    return this.epoch && this.epoch === localStorage.getItem(epochKey) &&
      this.generation === localStorage.getItem(generationKey);
  }

  destination(value) {
    try {
      if (!this.canWrite()) return;
      if (value) {
        sessionStorage.setItem(this.destinationKey, JSON.stringify({ epoch: this.epoch, generation: this.generation, value }));
        return;
      }
      const cached = JSON.parse(sessionStorage.getItem(this.destinationKey));
      if (cached?.epoch === this.epoch && cached.generation === this.generation) return cached.value;
    } catch {
      // The visible settings can still be fetched online.
    }
  }

  async open() {
    try {
      if (!navigator.locks || this.generation !== localStorage.getItem(generationKey)) return;
      const preferred = this.preferredKey();
      const candidates = Object.keys(localStorage)
        .filter((key) => key.startsWith(this.prefix))
        .map((key) => [key, this.read(key)])
        .filter(([, record]) => record)
        .sort((a, b) => Number(b[0] === preferred) - Number(a[0] === preferred) ||
          b[1].time - a[1].time);
      for (const [key] of candidates) {
        const claim = await this.claim(key, true);
        if (!claim) continue;
        this.key = key;
        this.stored = true;
        this.rememberKey();
        return claim.snapshot;
      }
      await this.claim(this.key, false);
      this.rememberKey();
    } catch {
      // The editor can still publish online and offer a copy on failure.
    }
  }

  preferredKey() {
    try {
      return sessionStorage.getItem(this.prefix);
    } catch {
      // The record may still be recoverable through local storage.
    }
  }

  rememberKey() {
    try {
      sessionStorage.setItem(this.prefix, this.key);
    } catch {
      // Record locking still isolates active tabs.
    }
  }

  read(key) {
    try {
      if (this.generation !== localStorage.getItem(generationKey)) return null;
      const record = JSON.parse(localStorage.getItem(key));
      return record?.generation === this.generation && (record.snapshot?.base > 0 || record.snapshot?.notices?.length) ? record : null;
    } catch {
      return null;
    }
  }

  claim(key, existing) {
    return new Promise((resolve) => {
      navigator.locks.request(key, { ifAvailable: true }, (lock) => {
        const record = existing && this.read(key);
        if (!lock || (existing && !record)) return resolve(null);
        return new Promise((release) => {
          this.release = release;
          resolve(record);
        });
      }).catch(() => resolve(null));
    });
  }

  write(snapshot) {
    try {
      if (!this.release || !this.canWrite()) return false;
      localStorage.setItem(this.key, JSON.stringify({
        generation: this.generation, time: Date.now(), snapshot,
      }));
      this.stored = true;
      return true;
    } catch {
      return false;
    }
  }

  remove() {
    try {
      if (this.stored && this.canWrite()) {
        localStorage.removeItem(this.key);
      }
      this.stored = false;
      return true;
    } catch {
      return false;
    }
  }
}
