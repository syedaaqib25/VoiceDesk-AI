/** Playbook language settings, shared by the editor, inspector and console header. */
export const LANGUAGES = [
  { code: "auto", label: "Auto-detect (Multilingual)" },
  { code: "en-IN", label: "English (India)" },
  { code: "en-US", label: "English (US)" },
  { code: "en-GB", label: "English (UK)" },
  { code: "hi-IN", label: "Hindi (India)" },
  { code: "ta-IN", label: "Tamil (India)" },
  { code: "te-IN", label: "Telugu (India)" },
  { code: "bn-IN", label: "Bengali (India)" },
  { code: "mr-IN", label: "Marathi (India)" },
  { code: "gu-IN", label: "Gujarati (India)" },
  { code: "kn-IN", label: "Kannada (India)" },
  { code: "ml-IN", label: "Malayalam (India)" },
  { code: "pa-IN", label: "Punjabi (India)" },
  { code: "ur-IN", label: "Urdu (India)" },
  { code: "es-ES", label: "Spanish (Spain)" },
  { code: "es-MX", label: "Spanish (Mexico)" },
  { code: "fr-FR", label: "French (France)" },
  { code: "de-DE", label: "German (Germany)" },
  { code: "pt-BR", label: "Portuguese (Brazil)" },
  { code: "ar-XA", label: "Arabic" },
  { code: "ja-JP", label: "Japanese (Japan)" },
  { code: "ko-KR", label: "Korean (South Korea)" },
  { code: "zh-CN", label: "Mandarin (China)" },
];

export function normalizeLanguage(value: string) {
  const code = value.trim();
  return code.toLowerCase() === "auto" ? "auto" : code;
}

export function validLanguage(code: string) {
  return code === "auto" || /^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*$/.test(code);
}

export function languageLabel(value: string) {
  const code = normalizeLanguage(value);
  if (code === "auto") return "Auto (Multilingual)";
  const preset = LANGUAGES.find((item) => item.code.toLowerCase() === code.toLowerCase());
  if (preset) return preset.label;
  if (!validLanguage(code)) return "Invalid language code";
  try {
    return new Intl.DisplayNames("en", { type: "language", fallback: "none" }).of(code) ?? code;
  } catch {
    // Some syntactically valid custom tags aren't recognized by the browser.
    return code;
  }
}

export function languageOptions(code: string) {
  if (LANGUAGES.some((item) => item.code === code)) return LANGUAGES;
  return [...LANGUAGES, { code, label: languageLabel(code) }];
}
