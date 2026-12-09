import type { ReactNode } from "react"

export type FormFieldProps = {
  label: string
  htmlFor: string
  error?: string
  hint?: string
  children: ReactNode
}

/** 项目 / 路径弹窗共用的字段外壳：标签、控件、错误或提示。 */
export function FormField({
  label,
  htmlFor,
  error,
  hint,
  children,
}: FormFieldProps) {
  return (
    <div className="pc-field">
      <label className="pc-label" htmlFor={htmlFor}>
        {label}
      </label>
      {children}
      {error ? (
        <p className="pc-field-error" role="alert">
          {error}
        </p>
      ) : hint ? (
        <p className="pc-field-hint">{hint}</p>
      ) : null}
    </div>
  )
}
