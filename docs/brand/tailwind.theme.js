/**
 * AlphaPulse Research Library Tailwind theme snippet.
 *
 * Tailwind v3: merge `theme.extend` into tailwind.config.js.
 * Tailwind v4: you can also map these in @theme in CSS; the CSS variables
 * in tokens.css remain the source of truth.
 *
 * Usage: className="bg-ap-surface text-ap-gain font-mono tabular-nums"
 */

/** @type {import('tailwindcss').Config} */
const researchLibraryTheme = {
  theme: {
    extend: {
      colors: {
        ap: {
          bg: "var(--ap-bg)",
          surface: "var(--ap-surface)",
          elevated: "var(--ap-elevated)",
          border: "var(--ap-border)",
          "border-strong": "var(--ap-border-strong)",
          text: "var(--ap-text)",
          secondary: "var(--ap-text-secondary)",
          muted: "var(--ap-text-muted)",
          brand: "var(--ap-brand)",
          "brand-hover": "var(--ap-brand-hover)",
          "brand-pressed": "var(--ap-brand-pressed)",
          "brand-text": "var(--ap-brand-text)",
          "brand-on": "var(--ap-brand-on)",
          "brand-subtle": "var(--ap-brand-subtle)",
          gain: "var(--ap-gain)",
          "gain-subtle": "var(--ap-gain-subtle)",
          loss: "var(--ap-loss)",
          "loss-subtle": "var(--ap-loss-subtle)",
          warning: "var(--ap-warning)",
          "warning-subtle": "var(--ap-warning-subtle)",
          info: "var(--ap-info)",
          "info-subtle": "var(--ap-info-subtle)",
          overlay: "var(--ap-overlay)",
          "focus-ring": "var(--ap-focus-ring)",
          chart: {
            1: "var(--ap-chart-1)",
            2: "var(--ap-chart-2)",
            3: "var(--ap-chart-3)",
            4: "var(--ap-chart-4)",
            5: "var(--ap-chart-5)",
            6: "var(--ap-chart-6)",
            7: "var(--ap-chart-7)",
            8: "var(--ap-chart-8)",
          },
        },
      },
      fontFamily: {
        display: ["Georgia", "Times New Roman", "serif"],
        sans: [
          "Inter",
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          "Segoe UI",
          "sans-serif",
        ],
        mono: [
          "IBM Plex Mono",
          "ui-monospace",
          "SF Mono",
          "Menlo",
          "Consolas",
          "monospace",
        ],
      },
      fontSize: {
        "ap-display": ["32px", { lineHeight: "40px", fontWeight: "600" }],
        "ap-title": ["34px", { lineHeight: "1.12", fontWeight: "600" }],
        "ap-heading": ["20px", { lineHeight: "28px", fontWeight: "600" }],
        "ap-subhead": ["16px", { lineHeight: "24px", fontWeight: "600" }],
        "ap-body": ["14px", { lineHeight: "20px", fontWeight: "400" }],
        "ap-caption": ["12px", { lineHeight: "16px", fontWeight: "400" }],
        "ap-micro": ["11px", { lineHeight: "14px", fontWeight: "500" }],
      },
      spacing: {
        1: "4px",
        1.5: "6px",
        2: "8px",
        3: "12px",
        4: "16px",
        5: "20px",
        6: "24px",
        8: "32px",
        10: "40px",
        12: "48px",
        16: "64px",
      },
      borderRadius: {
        sm: "var(--ap-radius-sm)",
        md: "var(--ap-radius-md)",
        lg: "var(--ap-radius-lg)",
        xl: "var(--ap-radius-xl)",
      },
      boxShadow: {
        "ap-popover": "var(--ap-shadow-popover)",
      },
      transitionDuration: {
        fast: "var(--ap-duration-fast)",
        DEFAULT: "var(--ap-duration)",
        slow: "var(--ap-duration-slow)",
      },
      transitionTimingFunction: {
        ap: "var(--ap-ease)",
      },
      ringColor: {
        ap: "var(--ap-focus-ring)",
      },
    },
  },
};

module.exports = researchLibraryTheme;
module.exports.researchLibraryTheme = researchLibraryTheme;
