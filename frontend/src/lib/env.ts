type RuntimeEnv = {
  VITE_CARTO_API_KEY?: string;
};

declare global {
  interface Window {
    __OGI_RUNTIME_CONFIG__?: RuntimeEnv;
  }
}

const runtimeEnv: RuntimeEnv =
  typeof window !== "undefined" && window.__OGI_RUNTIME_CONFIG__
    ? window.__OGI_RUNTIME_CONFIG__
    : {};

export function getEnv(key: keyof RuntimeEnv): string | undefined {
  const runtimeValue = runtimeEnv[key];
  if (runtimeValue && runtimeValue.length > 0) return runtimeValue;

  const buildValue = import.meta.env[key];
  if (typeof buildValue === "string" && buildValue.length > 0) return buildValue;

  return undefined;
}
