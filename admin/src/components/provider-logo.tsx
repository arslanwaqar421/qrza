import { providerLogo, providerShortName } from "@/lib/client/providers";

/** A bank's or wallet's logo, or its short name where we have none. Its full name stands beside it. */
export function ProviderLogo({ provider }: { provider: { code: string; name: string } }) {
  const logo = providerLogo(provider.code);
  return (
    <span className="provider-logo" aria-hidden="true">
      {logo ? (
        // eslint-disable-next-line @next/next/no-img-element -- a small fixed file
        <img src={logo} alt="" />
      ) : (
        providerShortName(provider)
      )}
    </span>
  );
}
