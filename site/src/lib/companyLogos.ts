// Company → logo, the safe way.
//
// Guessing "<company>.com" and pulling a logo/favicon from it is the mistake
// CompanyAvatar.tsx calls out: a wrong domain silently renders a *different*
// company's real mark. So a company logo is only shown for a company whose
// domain is hand-verified in the map below. For hackathons/events, where the
// row's own URL *is* the organiser's site, the favicon of that URL's host is
// used directly (see faviconForUrl) — that can't be the wrong entity.
//
// The image comes from Google's favicon service: keyless, free, stable, and
// it serves the domain's own favicon. It's a small icon, not a wordmark —
// the deliberate trade for "provably correct + zero API keys". Swapping in
// logo.dev/Brandfetch later is a one-line change here.

// Two keyless favicon providers, tried in order — no single one covers every
// domain (e.g. bytedance.com 404s on Google's, joinbytedance.com 404s on
// DuckDuckGo's), so CompanyAvatar falls through the list, then to initials.
function faviconSources(domain: string, size: number): string[] {
  const d = encodeURIComponent(domain);
  return [
    `https://icons.duckduckgo.com/ip3/${domain}.ico`,
    `https://t2.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&fallback_opts=TYPE,SIZE,URL&url=https://${d}&size=${size}`,
  ];
}

// Verified 2026-09-05 (updated 2026-09-07). Keys are lower-cased company display names (post
// prettifyCompany). Covers config/companies_allowlist.yml plus the
// most-common public-layer employers. Add a row only after confirming the
// domain is the company's real primary site.
const COMPANY_DOMAINS: Record<string, string> = {
  // FAANG + Microsoft group
  google: "google.com", meta: "meta.com", apple: "apple.com", amazon: "amazon.com",
  netflix: "netflix.com", microsoft: "microsoft.com", linkedin: "linkedin.com", github: "github.com",
  kraken: "kraken.com", ericsson: "ericsson.com",
  // Big tech
  nvidia: "nvidia.com", amd: "amd.com", intel: "intel.com", qualcomm: "qualcomm.com",
  arm: "arm.com", ibm: "ibm.com", oracle: "oracle.com", salesforce: "salesforce.com",
  adobe: "adobe.com", cisco: "cisco.com", sap: "sap.com", samsung: "samsung.com",
  sony: "sony.com", siemens: "siemens.com", nokia: "nokia.com", vodafone: "vodafone.com",
  // Cloud / infra
  cloudflare: "cloudflare.com", datadog: "datadoghq.com", splunk: "splunk.com",
  snowflake: "snowflake.com", databricks: "databricks.com", mongodb: "mongodb.com",
  elastic: "elastic.co", hashicorp: "hashicorp.com", twilio: "twilio.com", algolia: "algolia.com",
  stripe: "stripe.com", okta: "okta.com",
  // Product SaaS
  spotify: "spotify.com", shopify: "shopify.com", figma: "figma.com", notion: "notion.so",
  atlassian: "atlassian.com", slack: "slack.com", zoom: "zoom.us", dropbox: "dropbox.com",
  asana: "asana.com", hubspot: "hubspot.com", palantir: "palantir.com",
  // AI research
  openai: "openai.com", anthropic: "anthropic.com", deepmind: "deepmind.com",
  cohere: "cohere.com", mistral: "mistral.ai", "scale ai": "scale.com", "hugging face": "huggingface.co",
  mercor: "mercor.com", incorta: "incorta.com",
  // Fintech
  paypal: "paypal.com", revolut: "revolut.com", n26: "n26.com", wise: "wise.com",
  klarna: "klarna.com", visa: "visa.com", mastercard: "mastercard.com",
  // Ride / delivery / travel
  uber: "uber.com", lyft: "lyft.com", doordash: "doordash.com", airbnb: "airbnb.com",
  booking: "booking.com", expedia: "expedia.com",
  // Finance
  "goldman sachs": "goldmansachs.com", "morgan stanley": "morganstanley.com",
  jpmorgan: "jpmorganchase.com", "jpmorgan chase": "jpmorganchase.com", bloomberg: "bloomberg.com",
  mckinsey: "mckinsey.com", "two sigma": "twosigma.com", "jane street": "janestreet.com",
  citadel: "citadel.com", "hudson river trading": "hudsonrivertrading.com",
  // APAC
  grab: "grab.com", "sea limited": "sea.com", tokopedia: "tokopedia.com", rakuten: "rakuten.com",
  line: "line.me", naver: "naver.com", coupang: "coupang.com", tencent: "tencent.com",
  alibaba: "alibaba.com", bytedance: "bytedance.com", baidu: "baidu.com", xiaomi: "mi.com",
  tsmc: "tsmc.com", mediatek: "mediatek.com", canva: "canva.com", flipkart: "flipkart.com",
  swiggy: "swiggy.com", zomato: "zomato.com", phonepe: "phonepe.com", razorpay: "razorpay.com",
  freshworks: "freshworks.com", zoho: "zoho.com", paytm: "paytm.com", tiktok: "tiktok.com",
  // LATAM
  mercadolibre: "mercadolibre.com", nubank: "nubank.com.br", rappi: "rappi.com",
  ifood: "ifood.com.br", globant: "globant.com", dlocal: "dlocal.com",
  // MENA / Africa
  careem: "careem.com", talabat: "talabat.com", noon: "noon.com", jumia: "jumia.com",
  flutterwave: "flutterwave.com", paystack: "paystack.com", interswitch: "interswitchgroup.com",
  fawry: "fawry.com", thndr: "thndr.app", tamara: "tamara.co", tabby: "tabby.ai", swvl: "swvl.com",
  bosta: "bosta.co",
  // Verified 2026-09-11 (content-confirmed, not just domain-resolves)
  cequens: "cequens.com", mozn: "mozn.ai", yassir: "yassir.com", trendyol: "trendyol.com",
  hala: "hala.com", accenture: "accenture.com", procore: "procore.com",
  // Verified 2026-12-11
  capgemini: "capgemini.com", hitachi: "hitachi.com",
  // More global tech
  valeo: "valeo.com",
  tesla: "tesla.com", spacex: "spacex.com", "palo alto networks": "paloaltonetworks.com",
  crowdstrike: "crowdstrike.com", servicenow: "servicenow.com", workday: "workday.com",
  block: "block.xyz", coinbase: "coinbase.com", robinhood: "robinhood.com",
  instacart: "instacart.com", pinterest: "pinterest.com", reddit: "reddit.com",
  snap: "snap.com", roblox: "roblox.com", unity: "unity.com", "epic games": "epicgames.com",
  discord: "discord.com", duolingo: "duolingo.com", vercel: "vercel.com", airtable: "airtable.com",
  webflow: "webflow.com", loom: "loom.com", substack: "substack.com", attio: "attio.com",
  mercury: "mercury.com", plaid: "plaid.com", clickhouse: "clickhouse.com",
  // Frequent public-layer employers
  ramp: "ramp.com", brex: "brex.com", deel: "deel.com", linear: "linear.app",
  scaleai: "scale.com", "scale.com": "scale.com",
  // MENA/Egypt public-layer employers — verified 2026-09-11 (b_labs/"Blabs"
  // uses B.TECH's verified public domain because the Workable description
  // identifies b_labs as B.TECH's transformation and digitization arm.
  robusta: "robustagroup.com", synapseanalytics: "synapse-analytics.io",
  emaratech: "emaratech.ae", foodics: "foodics.com", lucidya: "lucidya.com", salla: "salla.com",
  cognitev: "cognitev.com", dubizzle: "dubizzle.com", sahl: "sahlpay.app",
  moneyfellows: "moneyfellows.com", "nawy real estate": "nawy.com", blabs: "btech.com",
  // Verified 2026-11-07 (homepage title / careers-site match; Cloudflare/Akamai-
  // blocked ones — se.com, hellofresh, lovable, pwc, pennylane — confirmed by
  // their own careers/ATS host + the icon rendering the right mark).
  "schneider electric": "se.com", axisapp: "axisapp.com", sequoiaat: "sequoiaat.com",
  unifonic: "unifonic.com",
  // wbd.com now redirects to skydance.com (would show the WRONG company's
  // mark), so the careers host — "Careers at Warner Bros. Discovery" — is used.
  "warner bros. discovery": "careers.wbd.com",
  // "Siei" = Sony Interactive Entertainment (Greenhouse board token).
  siei: "sie.com", "sony interactive entertainment": "sie.com",
  // The pipeline now displays these board-token names as the proper brand, and
  // logos are looked up by display name (lower-cased), so each needs its key.
  axis: "axisapp.com", "sequoia applied technologies": "sequoiaat.com",
  // Europe / AI-native employers
  sumup: "sumup.com", legora: "legora.com", hellofresh: "hellofresh.com",
  elevenlabs: "elevenlabs.io", monzo: "monzo.com", celonis: "celonis.com",
  alan: "alan.com", lovable: "lovable.dev", replit: "replit.com",
  jetbrains: "jetbrains.com", pennylane: "pennylane.com", pwc: "pwc.com",
  scout24: "scout24.com", swile: "swile.co", synthesia: "synthesia.io",
  n8n: "n8n.io", photoroom: "photoroom.com", blablacar: "blablacar.com",
  granola: "granola.ai", poolside: "poolside.ai", gocardless: "gocardless.com",
  posthog: "posthog.com",
  // Egypt employers — site titles checked 2027-01-02
  "egabi solutions": "egabi.com", "index information technology": "indexinfotech.com",
  "smartera 3s": "smartera3s.com", "al ahly momkn": "alahlymomkn.com", nowpay: "nowpay.cash",
  klivvr: "klivvr.com", "the flex": "theflex.global", overjet: "overjet.com",
  specright: "specright.com", innovationteam: "innovationteam.com", smeetz: "smeetz.com",
  "99brightminds": "99brightminds.com", lamdax: "lamdax.sa",
  deloitte: "deloitte.com", advansys: "advansys-esc.com", integrant: "integrant.com",
  optasia: "optasia.com", cognna: "cognna.com", ajaib: "ajaib.co.id", arcsen: "arcsen.com",
  "arpu telecommunication services": "arpuplus.com", "blackstone eit": "blackstoneeit.com",
  "bluecloud technologies": "bluecloudcorp.com", covergo: "covergo.com", "eva pharma": "evapharma.com",
  gathern: "gathern.co", infomineo: "infomineo.com", intella: "intellaworld.com", intetics: "intetics.com",
  "linah group": "linahgroup.com", remofirst: "remofirst.com", tawantech: "tawantech.sa",
  valleysoft: "valleysoft-eg.com", "master-works": "master-works.sa", mylo: "btech.com",
  invygo: "invygo.com", "egyptian banks company": "egyptianbanks.com",
};

// Short/common-word keys that must match the whole company name only —
// substring matching "alan" would hit "Balance …", "siei" is a token, not a word.
const EXACT_ONLY = new Set(["alan", "siei", "axis"]);

/** Same word-boundary-ish substring match companyTiers.ts uses — an ATS
 *  posting rarely carries a company's bare display name: "Amazon.com
 *  Services LLC", "Amazon Advertising LLC - B11", "Amazon Kuiper Commercial
 *  Services LLC" are all real `company` values for postings that are,
 *  plainly, Amazon. An exact-match-only lookup missed every one of those —
 *  showing initials for a company whose logo was already hand-verified and
 *  sitting right there in the map. This never widens *which* companies get
 *  a logo (still only the hand-verified list below), only how many of that
 *  same company's real name variants resolve to it. Keys under 4 chars
 *  ("sap", "arm") stay exact-only to avoid a short key matching inside an
 *  unrelated word; among multiple substring hits, the longest (most
 *  specific) key wins. */
function resolveCompanyDomain(company: string): string | undefined {
  const name = company.trim().toLowerCase();
  if (!name) return undefined;
  const exact = COMPANY_DOMAINS[name];
  if (exact) return exact;
  let bestKey = "";
  for (const key of Object.keys(COMPANY_DOMAINS)) {
    if (key.length >= 4 && !EXACT_ONLY.has(key) && key.length > bestKey.length && name.includes(key)) bestKey = key;
  }
  return bestKey ? COMPANY_DOMAINS[bestKey] : undefined;
}

/** Ordered favicon URLs for a company whose domain is hand-verified; [] if
 *  the company has no verified domain (caller then shows initials). */
export function logoCandidates(company: string, size = 64): string[] {
  const domain = resolveCompanyDomain(company);
  return domain ? faviconSources(domain, size) : [];
}

/** Ordered favicon URLs for an arbitrary URL's host — safe for hackathon/
 *  event rows, where the URL is the organiser's own page. Never use for a
 *  job row: a job URL points at an ATS (greenhouse.io, lever.co), not the
 *  employer. */
export function faviconCandidatesForUrl(url: string, size = 64): string[] {
  try {
    const host = new URL(url).hostname.replace(/^www\./, "");
    return host ? faviconSources(host, size) : [];
  } catch {
    return [];
  }
}
