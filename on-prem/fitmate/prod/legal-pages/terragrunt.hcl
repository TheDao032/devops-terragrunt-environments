# ─────────────────────────────────────────────────────────────────────────────
# legal-pages — fitmate.me/privacy and fitmate.me/terms answered at Cloudflare's EDGE.
#
# WHY
#   Google Play's privacy-policy URL AND account-deletion URL are both https://fitmate.me/privacy
#   (the App Store will use the same). fitmate.me is served from the k3s cluster through the
#   cloudflare-tunnel unit, so whenever the cluster is down the page answers 530 — measured
#   23/11, 06/12 and 29/12/2026. A store reviewer who opens a 530 rejects the app.
#   Legal pages should not depend on the app's infrastructure at all — they must be readable
#   exactly when the app is broken. This stays correct after prod moves off the laptop VM.
#
# HOW
#   A Worker bound to route patterns on fitmate.me + www.fitmate.me. It answers GET/HEAD for the
#   EXACT paths below from self-contained HTML in ./content/, and forwards every other request to
#   the origin (the tunnel) untouched. Proof of which path answered: response header
#   `x-served-by: edge-static-pages`.
#
# CONTENT — ONE SOURCE
#   ./content/*.html is the website's own server-rendered page (fitmate-website
#   src/app/{privacy,terms}/page.tsx), made self-contained by scripts/snapshot-legal-pages.py
#   (CSS + fonts inlined, scripts removed). The script REFUSES a page that still says
#   "BẢN NHÁP" / "chưa có giá trị ràng buộc pháp lý" or references /_next/.
#   Only pages present in ./content/ are served, so a page is added by snapshotting it.
#   After a change to either page:  python3 scripts/snapshot-legal-pages.py  → plan → apply.
#
# TOKEN — CLOUDFLARE_API_TOKEN (.envrc.local) needs, in addition to its tunnel/DNS/Access scopes:
#   Account · Workers Scripts · Edit      and      Zone (fitmate.me) · Workers Routes · Edit
#   Measured 2026-12-29: scripts READ works; zone workers/routes → "No access to the specified
#   resource". Plan succeeds without it; apply fails on the routes until it is added.
#
# Local state backend (IN-12): Cloudflare-only stack, no root.hcl — same pattern as
# cloudflare-tunnel / cloudflare-access.
# ─────────────────────────────────────────────────────────────────────────────

locals {
  environment_vars = read_terragrunt_config(find_in_parent_folders("env.hcl"))

  # Non-secret Cloudflare IDs for fitmate.me — same values as ../cloudflare-tunnel.
  account_id = "8165db744d029942b3f0f344f75c189d"
  zone_id    = "71113800c684f8e9bd342c4545f9aecd"

  content_dir = "${get_terragrunt_dir()}/content"
  # Only the page NAMES are needed here (for the routes); the module reads the HTML from content_dir.
  page_paths = [for f in fileset(local.content_dir, "*.html") : "/${trimsuffix(f, ".html")}"]

  hosts = ["fitmate.me", "www.fitmate.me"]
  route_patterns = flatten([
    for h in local.hosts : [for p in local.page_paths : "${h}${p}*"]
  ])
}

include "backend_local" {
  path = find_in_parent_folders("backend-local.hcl")
}

terraform {
  source = "../../../../../devops-terraform-modules//cloud/cloudflare-static-pages"
}

generate "versions" {
  path      = "versions.tf"
  if_exists = "overwrite_terragrunt"
  contents  = <<-EOF
    terraform {
      required_version = ">= 1.11.2, < 2.0.0"
      required_providers {
        cloudflare = {
          source  = "cloudflare/cloudflare"
          version = "~> 5.23"
        }
      }
    }
  EOF
}

generate "provider_cloudflare" {
  path      = "provider-cloudflare.tf"
  if_exists = "overwrite_terragrunt"
  contents  = <<-EOF
    provider "cloudflare" {
      # api_token from env.hcl's cloudflare_api_token local (= CLOUDFLARE_API_TOKEN env, .envrc.local).
      api_token = "${local.environment_vars.locals.cloudflare_api_token}"
    }
  EOF
}

inputs = {
  account_id  = local.account_id
  zone_id     = local.zone_id
  script_name = "fitmate-prod-legal-pages"
  # The module reads the files itself: passing ~1 MB of HTML as an input goes through TF_VAR_*
  # env vars and fails with "argument list too long" (measured with privacy + terms).
  pages_dir      = local.content_dir
  route_patterns = local.route_patterns
}
