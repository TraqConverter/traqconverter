"use client"

import { useEffect, useState } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import { api } from "@/lib/api"
import { isPaidTier, planDisplayName } from "@/lib/plans"
import { loadWallet } from "@/lib/plan"
import { CHECKOUT_RETURN_KEY } from "@/components/OutOfPages"

// Only same-app paths, so a stored value can't send the buyer elsewhere.
function readReturnPath(): string | null {
  try {
    const p = sessionStorage.getItem(CHECKOUT_RETURN_KEY)
    return p === "/new-translation" ? p : null
  } catch {
    return null
  }
}

const POLL_INTERVAL_MS = 1500
const MAX_POLLS = 20

export default function CheckoutSuccessPage() {
  const router = useRouter()
  const searchParams = useSearchParams()
  const sessionId = searchParams?.get("session_id")

  const [tier, setTier] = useState<string | null>(null)
  const [tries, setTries] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [returnTo] = useState(readReturnPath)

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | null = null

    // The cached wallet still holds the old plan; refresh it so paywalls lift without a reload.
    const finish = () => {
      void loadWallet(true)
      try {
        sessionStorage.removeItem(CHECKOUT_RETURN_KEY)
      } catch {}
      setTimeout(() => router.push(returnTo ?? "/billing"), 800)
    }

    const settle = (t: string) => {
      if (cancelled) return
      setTier(t)
      if (isPaidTier(t)) finish()
    }

    const apply = async () => {

      if (sessionId) {
        try {
          const res = await api.post(
            "/subscription/sync-session",
            null,
            { params: { session_id: sessionId } }
          )
          const data = res.data || {}
          const t = (data.tier || "").toUpperCase()
          if (isPaidTier(t)) {
            settle(t)
            return
          }
          if (data.kind === "credits" || data.status === "success") {

            setTier("CREDITS")
            finish()
            return
          }
        } catch (err: any) {
          console.warn("sync-session failed:", err?.response?.data?.detail)
        }
      }

      let initialCredits: number | null = null
      let polls = 0
      const poll = async () => {
        try {
          const res = await api.get("/billing/wallet")
          if (cancelled) return
          const t = (res.data?.tier || "").toUpperCase()
          setTier(t)
          if (isPaidTier(t)) {
            finish()
            return
          }

          const tot = Number(res.data?.total_credits ?? 0)
          if (initialCredits === null) {
            initialCredits = tot
          } else if (tot > initialCredits) {
            setTier("CREDITS")
            finish()
            return
          }
        } catch {
          // A failed poll still counts, so the waiting message appears even if the wallet is unreachable.
        }
        polls += 1
        setTries(polls)
        if (!cancelled && polls < MAX_POLLS) {
          timer = setTimeout(poll, POLL_INTERVAL_MS)
        }
      }
      poll()
    }

    apply()

    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [router, sessionId, returnTo])

  const stillWaiting = tries >= MAX_POLLS

  const upgraded = isPaidTier(tier)
  const creditsLanded = tier === "CREDITS"
  const settled = upgraded || creditsLanded

  return (
    <div className="min-h-[70vh] flex items-center justify-center px-4">
      <div
        className="w-full max-w-md rounded-2xl p-8 text-center"
        style={{
          background: "#ffffff",
          border: "1px solid #e7ddc5",
          boxShadow: "0 1px 2px rgba(30,30,20,0.04)",
        }}
      >
        <div
          className="w-16 h-16 rounded-2xl flex items-center justify-center mx-auto mb-5"
          style={{ background: "#cfe6e2", color: "#0a7870" }}
        >
          <svg
            width="28"
            height="28"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14" />
            <polyline points="22 4 12 14.01 9 11.01" />
          </svg>
        </div>

        <div
          className="text-[11px] font-semibold tracking-[0.18em] mb-1"
          style={{ color: "#0a7870" }}
        >
          PAYMENT CONFIRMED
        </div>
        <h1
          className="text-[24px] font-semibold tracking-tight mb-2"
          style={{ color: "#1f2a2e" }}
        >
          {upgraded
            ? `You're on the ${planDisplayName(tier)} plan!`
            : creditsLanded
            ? "Credits added to your wallet"
            : "Thanks for your payment"}
        </h1>
        <p
          className="text-sm leading-relaxed mb-6"
          style={{ color: "#6b6558" }}
        >
          {upgraded
            ? `Your credits are loaded and your features are unlocked. ${returnTo ? "Taking you back to your upload…" : "Redirecting you to billing…"}`
            : creditsLanded
            ? `Your pages have been added. ${returnTo ? "Taking you back to your upload…" : "Redirecting you to billing…"}`
            : stillWaiting
            ? "Stripe usually confirms within a few seconds. If your plan still doesn't update, refresh this page or check your Stripe dashboard."
            : "We're confirming your payment with Stripe — this normally takes 5–10 seconds."}
        </p>

        {error && (
          <div
            className="text-sm rounded-lg px-3 py-2 mb-4 text-left"
            style={{ background: "#f2d4cf", color: "#7a2f24" }}
          >
            {error}
          </div>
        )}

        {!settled && !stillWaiting && (
          <div className="flex items-center justify-center gap-2">
            <span
              className="inline-block w-2 h-2 rounded-full animate-pulse"
              style={{ background: "#0a7870" }}
            />
            <span
              className="inline-block w-2 h-2 rounded-full animate-pulse"
              style={{ background: "#0a7870", animationDelay: "0.15s" }}
            />
            <span
              className="inline-block w-2 h-2 rounded-full animate-pulse"
              style={{ background: "#0a7870", animationDelay: "0.3s" }}
            />
          </div>
        )}

        <div className="flex items-center justify-center gap-2 mt-6">
          <button
            type="button"
            onClick={() => router.push("/billing")}
            className="px-4 py-2 rounded-full text-sm font-semibold"
            style={{ background: "#0a7870", color: "#fff" }}
          >
            Go to billing
          </button>
          <button
            type="button"
            onClick={() => router.push("/dashboard")}
            className="px-4 py-2 rounded-full text-sm font-semibold"
            style={{
              background: "#ffffff",
              color: "#1f2a2e",
              border: "1px solid #e7ddc5",
            }}
          >
            Open dashboard
          </button>
        </div>
      </div>
    </div>
  )
}
