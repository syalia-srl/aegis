// Pi loads this extension before selecting a model. Pi still owns storage,
// credential resolution and the Anthropic transport for each request.
import { builtinProviders } from "@earendil-works/pi-ai/providers/all";

function developerKey(value) {
  return typeof value === "string" && /^sk-ant-api03-[A-Za-z0-9_-]+$/.test(value)
    && !value.includes("sk-ant-oat");
}

function keyOnly(provider) {
  // models.json and other Pi settings can add headers after auth resolution.
  // Check the final options before either native transport can send them.
  function guarded(stream) {
    return (model, context, options) => {
      const headers = [...Object.keys(model.headers ?? {}), ...Object.keys(options?.headers ?? {})];
      if (!developerKey(options?.apiKey) || headers.some(name => /^(authorization|x-api-key)$/i.test(name))) {
        throw new Error("Anthropic in Aegis Pi sessions requires a developer API key without an authentication header override.");
      }
      return stream(model, context, options);
    };
  }

  return {
    ...provider,
    auth: {
      apiKey: {
        async resolve({ credential, ctx }) {
          const key = credential ? credential.key : await ctx.env("ANTHROPIC_API_KEY");
          if (developerKey(key)) {
            return { auth: { apiKey: key }, source: credential ? "stored API key" : "ANTHROPIC_API_KEY" };
          }
        },
      },
    },
    stream: guarded(provider.stream),
    streamSimple: guarded(provider.streamSimple),
  };
}

export default function anthropicApiKey(pi) {
  const builtin = builtinProviders().find(provider => provider.id === "anthropic");
  const anthropic = keyOnly(builtin);
  pi.registerProvider(anthropic);
  pi.on("session_shutdown", (_event, ctx) => {
    ctx.ui.notify("Aegis Pi Anthropic API-key policy inactive", "info");
  });
  pi.on("session_start", (_event, ctx) => {
    const registry = ctx.modelRegistry;
    const restricted = new Map([["anthropic", anthropic]]);
    for (const model of registry.getAll()) {
      if (restricted.has(model.provider)) continue;
      if (URL.parse(model.baseUrl)?.hostname.replace(/\.$/, "") !== "api.anthropic.com") continue;
      const alias = keyOnly(registry.getProvider(model.provider));
      pi.registerProvider(alias);
      restricted.set(model.provider, alias);
    }
    for (const [id, provider] of restricted) {
      const active = registry.getProvider(id);
      if (!active || active.auth.oauth || registry.getRegisteredNativeProvider(id) !== provider) return;
    }
    if (registry.getAll().some(model => restricted.has(model.provider) && model.api !== "anthropic-messages")) return;
    ctx.ui.notify("Aegis Pi Anthropic API-key policy active", "info");
  });
}
