# Changelog

All dates are IST. Newest first.

## 2026-11-30
- **Changes in your ad account** section on every dashboard: new campaigns, ad sets and ads (with their dates),
  pauses, turn-ons, removals, ads rejected by Meta, and daily budget raises/cuts. Each hourly refresh compares the
  account with what the last refresh saw, kept inside that brand's own encrypted page, so nothing new is stored in
  the repo in plain text. The first refresh fills in new campaigns/ad sets/ads of the last 30 days; pauses and
  budget changes are tracked from then on. If the extra Windsor pull fails, the numbers still update.

## 2026-11-29
- First version of the Proton Labs client dashboards: passcode-protected pages under `d/`, built hourly by
  `scripts/build_dashboards.py` from Windsor.ai (Meta Ads).
- A brand can combine several ad accounts; totals plus a per-account table.
- Billing timeline that rolls into a new cycle by itself (default 60 days).
- Newsletter section fed by `newsletter.json`. No AI suggestions anywhere.
