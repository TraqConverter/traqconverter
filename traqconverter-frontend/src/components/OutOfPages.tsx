"use client"

import { useState } from "react"
import Link from "next/link"
import { api } from "@/lib/api"
import { useWallet } from "@/lib/plan"
import { euro, euroCents, pagesLabel, usePlans, type CreditPack } from "@/lib/plans"

// The success page sends the buyer back here instead of to billing.
export const CHECKOUT_RETURN_KEY = "checkout:return"

export type Shortfall = { needed: number; available: number }

// The 402 the upload route answers with when a document has more pages than are left.
export function shortfallFrom(err: unknown): Shortfall | null {
  const r = (err as { response?: { status?: number; data?: Record<string, unknown> } })?.response
  if (r?.status !== 402 || r.data?.code !== "insufficient_credits") return null
  return { needed: Number(r.data.pages_needed) || 0, available: Number(r.data.pages_available) || 0 }
}

export default function OutOfPages({ needed, available, batch = false }: Shortfall & { batch?: boolean }) {
  const catalog = usePlans()
  const wallet = useWallet()
  const [busy, setBusy] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  const short = Math.max(1, needed - available)
  const payg = (wallet?.pack_pricing ?? "payg") === "payg"
  const onTrial = wallet?.tier === "TRIAL" || wallet?.tier === "EXPIRED"
  const canBuy = wallet?.can_manage_billing ?? true

  const packs = (catalog?.credit_packs ?? []).filter((p) => (payg ? p.payg_available : p.available))
  // The smallest pack that covers the gap, then the next one up as the better-value choice.
  const fitIdx = packs.findIndex((p) => p.credits >= short)
  const offered = fitIdx === -1 ? [] : packs.slice(fitIdx, fitIdx + 2)
  const plan = (catalog?.plans ?? []).find((p) => p.available && p.credits >= needed)

  const buy = async (pack: CreditPack) => {
    setError(null)
    setBusy(pack.credits)
    try {
      const res = await api.post("/subscription/purchase-credits", null, { params: { amount: pack.credits } })
      if (!res.data?.checkout_url) throw new Error("No checkout URL returned")
      try {
        sessionStorage.setItem(CHECKOUT_RETURN_KEY, "/new-translation")
      } catch {}
      window.location.href = res.data.checkout_url
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      setError(typeof detail === "string" && detail ? detail : "Couldn't start checkout. Please try again.")
      setBusy(null)
    }
  }

  const what = batch ? `These documents have ${pagesLabel(needed)}` : `This document has ${pagesLabel(needed)}`
  const headline =
    available > 0
      ? `${what}. You have ${pagesLabel(available)} left.`
      : onTrial && wallet?.trial_days_left === 0
      ? `Your free trial has ended. ${what}.`
      : `${what} and you have none left.`

  return (
    <div
      role="alert"
      className="rounded-2xl p-5 mt-3 text-left"
      style={{ background: "#fbf7ec", border: "1px solid #e7ddc5" }}
    >
      <div className="text-[15px] font-semibold mb-1" style={{ color: "#1f2a2e" }}>
        {headline}
      </div>
      <p className="text-sm mb-4" style={{ color: "#6b6558" }}>
        {canBuy
          ? `Add ${pagesLabel(short)} or more to translate ${batch ? "them" : "it"}. You come back here after paying.`
          : `Ask your team owner to add ${pagesLabel(short)} or more, then upload again.`}
      </p>

      {canBuy && offered.length > 0 && (
        <div className="space-y-2">
          {offered.map((p, i) => {
            const price = payg ? p.payg_price_cents : p.price_cents
            const perPage = payg ? p.payg_price_per_page_eur : p.price_per_page_eur
            return (
              <button
                key={p.credits}
                type="button"
                onClick={() => buy(p)}
                disabled={busy !== null}
                className="w-full flex items-center justify-between gap-3 px-4 py-2.5 rounded-xl text-sm font-semibold transition disabled:opacity-60"
                style={
                  i === 0
                    ? { background: "#0a7870", color: "#fff" }
                    : { background: "#ffffff", color: "#1f2a2e", border: "1px solid #e7ddc5" }
                }
              >
                <span>{busy === p.credits ? "Opening checkout…" : `Buy ${p.credits} pages`}</span>
                <span className="font-normal" style={{ opacity: 0.85 }}>
                  {euroCents(price)} · {euroCents(Math.round(perPage * 100))} a page
                </span>
              </button>
            )
          })}
        </div>
      )}

      {canBuy && plan && (
        <p className="text-xs mt-3" style={{ color: "#6b6558" }}>
          Translating every month?{" "}
          <Link href="/billing" className="font-semibold underline" style={{ color: "#0a7870" }}>
            {plan.name} is {euro(plan.price_eur)} a month for {plan.credits} pages
          </Link>
          {payg && offered.length > 0 ? ", and page packs cost less on a plan." : "."}
        </p>
      )}

      {canBuy && !offered.length && !plan && catalog && (
        <p className="text-sm" style={{ color: "#6b6558" }}>
          That&apos;s more than our packs and plans cover.{" "}
          <a href={`mailto:${catalog.contact_email}`} className="font-semibold underline" style={{ color: "#0a7870" }}>
            Write to us
          </a>{" "}
          and we&apos;ll set up the pages you need.
        </p>
      )}

      {payg && canBuy && offered.length > 0 && (
        <p className="text-xs mt-3" style={{ color: "#8a8270" }}>
          Bought pages never expire.
        </p>
      )}

      {error && (
        <div className="text-sm rounded-lg px-3 py-2 mt-3" style={{ background: "#f2d4cf", color: "#7a2f24" }}>
          {error}
        </div>
      )}
    </div>
  )
}
