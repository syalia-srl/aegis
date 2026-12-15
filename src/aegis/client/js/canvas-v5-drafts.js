// The trusted editor writes before returning from an input event, including
// the interval before autosave. Origin storage supplies the server/profile
// boundary. A record lock keeps simultaneous tabs on independent drafts.
const namespace = "aegis.canvas-draft.v1:";
const generationKey = namespace + "generation";

export function clearCanvasDrafts() {
  try {
    localStorage.setItem(generationKey, String(Date.now()));
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith(namespace) && key !== generationKey) localStorage.removeItem(key);
    }
  } catch {
    // The device store can be unavailable.
  }
}

export class CanvasDraft {
  constructor(scope, id) {
    this.prefix = namespace + JSON.stringify(scope) + ":";
    this.key = this.prefix + id;
  }

  async open() {
    try {
      if (!navigator.locks) return;
      this.generation = localStorage.getItem(generationKey);
      const candidates = Object.keys(localStorage)
        .filter((key) => key.startsWith(this.prefix))
        .map((key) => [key, this.read(key)])
        .filter(([, record]) => record)
        .sort((a, b) => b[1].time - a[1].time);
      for (const [key] of candidates) {
        const claim = await this.claim(key, true);
        if (!claim) continue;
        this.key = key;
        this.stored = true;
        return claim.snapshot;
      }
      await this.claim(this.key, false);
    } catch {
      // The editor can still publish online and offer a copy on failure.
    }
  }

  read(key) {
    try {
      const record = JSON.parse(localStorage.getItem(key));
      return record?.generation === this.generation && record.snapshot?.base > 0 ? record : null;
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
      if (!this.release || this.generation !== localStorage.getItem(generationKey)) return false;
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
      if (this.stored && this.generation === localStorage.getItem(generationKey)) {
        localStorage.removeItem(this.key);
      }
      this.stored = false;
      return true;
    } catch {
      return false;
    }
  }
}
