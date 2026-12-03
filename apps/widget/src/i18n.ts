import type { WidgetMessages } from "./types";

const ENGLISH: WidgetMessages = {
  regionLabel: "Bid readiness analysis",
  poweredBy: "Evidence engine by TenderAI",
  scoreLabel: "Readiness score",
  decisionReady: "Ready to bid",
  decisionReview: "Review needed",
  decisionNoGo: "Do not bid yet",
  evidenceLedger: "Evidence ledger",
  requirements: "requirements",
  matched: "Matched",
  weak: "Needs review",
  missing: "Missing",
  unknown: "Unverified",
  critical: "Critical",
  secondary: "Secondary",
  evidence: "Evidence",
  requiredAction: "Required action",
  source: "Source",
  page: "Page",
  clause: "Clause",
  openSource: "Open source",
  showDetails: "Show evidence details",
  hideDetails: "Hide evidence details",
  primaryDefault: "Get assisted bid pack",
  analysisInProgress: "Checking bid readiness",
  loadingBody: "Matching tender clauses against your verified evidence.",
  errorTitle: "Readiness check unavailable",
  errorBody: "The analysis could not be loaded. Check the report link and try again.",
  retry: "Try again",
  emptyTitle: "No readiness report yet",
  emptyBody: "Run a readiness check to map tender clauses to bidder evidence.",
  updated: "Updated",
  automationConfidence: "Extraction confidence",
  humanReview: "Human review required",
  tenderReference: "Tender",
  sourceExcerpt: "Source excerpt",
  noSource: "Source reference pending"
};

const HINDI: WidgetMessages = {
  regionLabel: "बोली तैयारी विश्लेषण",
  poweredBy: "TenderAI का एविडेंस इंजन",
  scoreLabel: "तैयारी स्कोर",
  decisionReady: "बोली के लिए तैयार",
  decisionReview: "समीक्षा ज़रूरी",
  decisionNoGo: "अभी बोली न लगाएँ",
  evidenceLedger: "प्रमाण रजिस्टर",
  requirements: "आवश्यकताएँ",
  matched: "मिलान हुआ",
  weak: "समीक्षा चाहिए",
  missing: "अनुपलब्ध",
  unknown: "असत्यापित",
  critical: "महत्वपूर्ण",
  secondary: "द्वितीयक",
  evidence: "प्रमाण",
  requiredAction: "ज़रूरी कार्रवाई",
  source: "स्रोत",
  page: "पृष्ठ",
  clause: "धारा",
  openSource: "स्रोत खोलें",
  showDetails: "प्रमाण का विवरण दिखाएँ",
  hideDetails: "प्रमाण का विवरण छिपाएँ",
  primaryDefault: "सहायता प्राप्त बोली पैक लें",
  analysisInProgress: "बोली तैयारी की जाँच जारी है",
  loadingBody: "निविदा धाराओं का सत्यापित प्रमाणों से मिलान हो रहा है।",
  errorTitle: "तैयारी जाँच उपलब्ध नहीं है",
  errorBody: "विश्लेषण लोड नहीं हुआ। रिपोर्ट लिंक जाँचें और फिर प्रयास करें।",
  retry: "फिर प्रयास करें",
  emptyTitle: "अभी कोई तैयारी रिपोर्ट नहीं है",
  emptyBody: "निविदा धाराओं को बोलीदाता प्रमाणों से मिलाने के लिए तैयारी जाँच चलाएँ।",
  updated: "अपडेट",
  automationConfidence: "निष्कर्षण विश्वसनीयता",
  humanReview: "मानवीय समीक्षा आवश्यक",
  tenderReference: "निविदा",
  sourceExcerpt: "स्रोत अंश",
  noSource: "स्रोत संदर्भ लंबित"
};

const localeRegistry = new Map<string, WidgetMessages>([
  ["en", ENGLISH],
  ["hi", HINDI]
]);

function localeKey(locale: string): string {
  return locale.trim().toLowerCase().split("-")[0] || "en";
}

export function registerWidgetLocale(locale: string, messages: WidgetMessages): void {
  const key = localeKey(locale);
  if (!key) throw new Error("A locale identifier is required.");
  localeRegistry.set(key, { ...messages });
}

export function getWidgetMessages(
  locale = "en",
  overrides?: Partial<WidgetMessages>
): WidgetMessages {
  const messages = localeRegistry.get(localeKey(locale)) ?? ENGLISH;
  return { ...messages, ...overrides };
}

export function getIntlLocale(locale = "en"): string {
  return localeKey(locale) === "hi" ? "hi-IN" : locale || "en-IN";
}
