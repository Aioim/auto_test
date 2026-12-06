export function BrandMark({ className }: { className?: string }) {
  return (
    <span
      className={`inline-flex size-5 shrink-0 overflow-hidden rounded-[6px] ${className ?? ""}`}
      aria-hidden="true"
    >
      <svg
        viewBox="0 0 64 64"
        fill="none"
        className="size-full"
        shapeRendering="geometricPrecision"
      >
        <rect width="64" height="64" rx="18" fill="#4457E8" />
        <path
          d="M24.2 36H39.8"
          stroke="#FFFFFF"
          strokeWidth="8.6"
          strokeLinecap="round"
        />
        <path
          d="M32 17L45.5 46"
          stroke="#C7CEF8"
          strokeWidth="8.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M32 17L18.5 46"
          stroke="#FFFFFF"
          strokeWidth="8.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M12 1C12.9 7.6 16.4 11.1 23 12C16.4 12.9 12.9 16.4 12 23C11.1 16.4 7.6 12.9 1 12C7.6 11.1 11.1 7.6 12 1Z"
          transform="translate(43 7) scale(0.583333)"
          fill="#C7CEF8"
        />
      </svg>
    </span>
  )
}
