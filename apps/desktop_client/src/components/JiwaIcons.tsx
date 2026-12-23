import React from "react";

/** Stylized geometric 'A' / compass delta mark matching the Jiwa screenshots. */
export function JiwaLogo({ size = 24 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-label="Jiwa"
      style={{ display: "block", flexShrink: 0 }}
    >
      <path
        d="M16 3L5.5 28L12.6 24.4L16 15.8L19.4 24.4L26.5 28L16 3Z"
        fill="currentColor"
      />
      <path d="M16 18.6L13.5 25L16 23.6L18.5 25L16 18.6Z" fill="currentColor" opacity="0.5" />
    </svg>
  );
}

/** 7-bar minimalist voice waveform matching the Home screen centerpiece. */
export function WaveformIcon({ size = 56, active = false }: { size?: number; active?: boolean }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 56 56"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={active ? "jiwa-wave-active" : undefined}
      style={{ display: "block" }}
    >
      <rect x="6" y="23" width="4" height="10" rx="2" fill="currentColor" />
      <rect x="13" y="16" width="4" height="24" rx="2" fill="currentColor" />
      <rect x="20" y="11" width="4" height="34" rx="2" fill="currentColor" />
      <rect x="27" y="18" width="4" height="20" rx="2" fill="currentColor" />
      <rect x="34" y="10" width="4" height="36" rx="2" fill="currentColor" />
      <rect x="41" y="17" width="4" height="22" rx="2" fill="currentColor" />
      <rect x="48" y="23" width="4" height="10" rx="2" fill="currentColor" />
    </svg>
  );
}

export function ToggleSwitch({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label || "Toggle"}
      className={`jiwa-switch ${checked ? "on" : ""}`}
      onClick={() => onChange(!checked)}
    >
      <span className="jiwa-switch-thumb" />
    </button>
  );
}
