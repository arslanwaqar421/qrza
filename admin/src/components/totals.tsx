"use client";

import { useEffect, useRef, useState } from "react";

import { formatAmount, tidyAmount } from "@/lib/client/money";

const COUNT_MS = 420;

function calm(): boolean {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? true;
}

/**
 * An amount that counts to its new value when it changes. The steps between are
 * only for show; what it starts and ends on is the API's exact text.
 */
export function CountUp({ amount }: { amount: string }) {
  const [step, setStep] = useState<string | null>(null);
  const shown = useRef(amount);

  useEffect(() => {
    const from = Number(shown.current);
    const to = Number(amount);
    shown.current = amount;
    if (from === to || !Number.isFinite(from) || !Number.isFinite(to) || calm()) return;
    const start = performance.now();
    let frame = requestAnimationFrame(function next(now) {
      const part = Math.min(1, Math.max(0, (now - start) / COUNT_MS));
      const eased = 1 - (1 - part) ** 3;
      setStep(part < 1 ? String(Math.round(from + (to - from) * eased)) : null);
      if (part < 1) frame = requestAnimationFrame(next);
    });
    return () => {
      cancelAnimationFrame(frame);
      setStep(null);
    };
  }, [amount]);

  return <>{tidyAmount(step ?? amount)}</>;
}

/** A large amount, its currency smaller in front. */
export function Hero({ currency, amount }: { currency: string; amount: string }) {
  return (
    <p className="hero">
      <small>{currency} </small>
      <CountUp amount={amount} />
    </p>
  );
}

/** The width of a part, from its amount. Only a shape: the exact amount stands beside it. */
function weight(amount: string): number {
  return Math.max(0, Number(amount) || 0);
}

/** Where someone stands: the net, then what is owed to them beside what they owe. */
export function Totals({
  label,
  currency,
  owedToMe,
  iOwe,
  net,
}: {
  label: string;
  currency: string;
  owedToMe: string;
  iOwe: string;
  net: string;
}) {
  const sign = formatAmount(net)?.sign;
  const owed = weight(owedToMe);
  const owe = weight(iOwe);
  return (
    <section aria-label={label}>
      <p className="lead">
        {sign === undefined
          ? "Your net can't be shown"
          : sign === 0
            ? "You're all square"
            : sign > 0
              ? "Overall, you get back"
              : "Overall, you owe"}
      </p>
      {sign !== undefined && <Hero currency={currency} amount={net.trim().replace(/^-/, "")} />}
      <div className="split" aria-hidden="true">
        {owed + owe === 0 ? (
          <span style={{ flexGrow: 1 }} />
        ) : (
          <>
            {owed > 0 && <span className="is-owed" style={{ flexGrow: owed }} />}
            {owe > 0 && <span className="is-owe" style={{ flexGrow: owe }} />}
          </>
        )}
      </div>
      <dl className="pair">
        <div>
          <dt className="sub">Owed to you</dt>
          <dd className="amount owed">
            {currency} <CountUp amount={owedToMe} />
          </dd>
        </div>
        <div>
          <dt className="sub">You owe</dt>
          <dd className="amount owe">
            {currency} <CountUp amount={iOwe} />
          </dd>
        </div>
      </dl>
    </section>
  );
}
