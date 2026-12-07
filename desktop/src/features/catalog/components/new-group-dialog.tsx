import * as React from "react"
import { FilePlus2Icon, XIcon } from "lucide-react"

import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog"

import { DATA_SOURCES } from "../data/data-sources"
import type { DataSourceKey, DraftGroupInput } from "../types"

export type NewGroupDialogProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  files: { file: string; path: string }[]
  onCreate: (input: DraftGroupInput) => void
  onToast: (message: string, kind?: "warn") => void
}

const DEFAULT_FIELDS = "desc, user_id, expected_status"

export function NewGroupDialog({
  open,
  onOpenChange,
  files,
  onCreate,
  onToast,
}: NewGroupDialogProps) {
  const [file, setFile] = React.useState(files[0]?.file ?? "api_user_cases.yaml")
  const [group, setGroup] = React.useState("")
  const [desc, setDesc] = React.useState("")
  const [fields, setFields] = React.useState(DEFAULT_FIELDS)
  const [rows, setRows] = React.useState("1")
  const [sources, setSources] = React.useState<DataSourceKey[]>(["beta"])
  const [groupInvalid, setGroupInvalid] = React.useState(false)
  const groupRef = React.useRef<HTMLInputElement>(null)

  const toggleSource = (key: DataSourceKey) => {
    setSources((prev) =>
      prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key]
    )
  }

  const submit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!group.trim()) {
      setGroupInvalid(true)
      groupRef.current?.focus()
      onToast("请先填写 group 名", "warn")
      return
    }
    if (!fields.trim()) {
      onToast("至少定义一个字段", "warn")
      return
    }
    if (!sources.length) {
      onToast("至少选择一个数据来源", "warn")
      return
    }
    onCreate({
      file,
      group: group.trim(),
      desc: desc.trim(),
      fields: fields
        .split(",")
        .map((field) => field.trim())
        .filter(Boolean),
      rows: Math.max(1, Number(rows) || 1),
      sources,
    })
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        showCloseButton={false}
        className="cat-dialog cat-scope gap-0 overflow-hidden p-0 sm:max-w-[640px]"
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          groupRef.current?.focus()
        }}
      >
        <div className="cat-dialog-head">
          <span className="cat-dialog-icon">
            <FilePlus2Icon aria-hidden="true" />
          </span>
          <div className="cat-dialog-title">
            <DialogTitle>新增数据组</DialogTitle>
            <DialogDescription>
              在选中的 YAML 文件里新增一个 group 草稿。提交后走分支 + PR，
              校验结果与引用关系会自动刷新。
            </DialogDescription>
          </div>
          <DialogClose asChild>
            <button
              type="button"
              className="cat-icon-btn"
              aria-label="关闭"
              title="关闭"
            >
              <XIcon aria-hidden="true" />
            </button>
          </DialogClose>
        </div>

        <form onSubmit={submit}>
          <div className="cat-dialog-body">
            <div className="cat-form-row">
              <label className="cat-form-label" htmlFor="data-new-file">
                文件
              </label>
              <select
                id="data-new-file"
                className="cat-select"
                value={file}
                onChange={(event) => setFile(event.target.value)}
              >
                {files.map((item) => (
                  <option key={item.file} value={item.file}>
                    test_cases/{item.file}
                  </option>
                ))}
              </select>
              <div className="cat-form-help">
                字段名必须和 pytest 测试函数的参数名完全一致。
              </div>
            </div>

            <div className="cat-form-grid">
              <div className="cat-form-row">
                <label className="cat-form-label" htmlFor="data-new-group">
                  group 名
                </label>
                <input
                  ref={groupRef}
                  id="data-new-group"
                  className={`cat-input mono${groupInvalid ? " invalid" : ""}`}
                  value={group}
                  onChange={(event) => {
                    setGroup(event.target.value)
                    if (groupInvalid) setGroupInvalid(false)
                  }}
                  placeholder="create_coupon"
                  autoComplete="off"
                  aria-invalid={groupInvalid}
                />
              </div>
              <div className="cat-form-row">
                <label className="cat-form-label" htmlFor="data-new-rows">
                  参数行数
                </label>
                <input
                  id="data-new-rows"
                  type="number"
                  min={1}
                  max={20}
                  className="cat-input"
                  value={rows}
                  onChange={(event) => setRows(event.target.value)}
                />
              </div>
            </div>

            <div className="cat-form-row">
              <label className="cat-form-label" htmlFor="data-new-fields">
                字段
              </label>
              <input
                id="data-new-fields"
                className="cat-input mono"
                value={fields}
                onChange={(event) => setFields(event.target.value)}
                placeholder="desc, request_data, expected_status"
                autoComplete="off"
              />
              <div className="cat-form-help">
                逗号分隔；同一组内所有行的字段集合必须一致。
              </div>
            </div>

            <div className="cat-form-row">
              <span className="cat-form-label">数据来源</span>
              <div className="cat-check-group">
                {DATA_SOURCES.map((source) => (
                  <label className="cat-check" key={source.key}>
                    <input
                      type="checkbox"
                      checked={sources.includes(source.key)}
                      onChange={() => toggleSource(source.key)}
                    />
                    <span>
                      {source.label} · {source.name}
                    </span>
                    <code>{source.host}</code>
                  </label>
                ))}
              </div>
              <div className="cat-form-help">
                prod 只读且禁止 UI 自动化；写入类数据请选 beta / alpha。
              </div>
            </div>

            <div className="cat-form-row last">
              <label className="cat-form-label" htmlFor="data-new-desc">
                说明
              </label>
              <textarea
                id="data-new-desc"
                className="cat-input cat-textarea"
                value={desc}
                onChange={(event) => setDesc(event.target.value)}
                placeholder="这组数据覆盖什么场景，断言哪些字段。"
              />
            </div>
          </div>

          <div className="cat-dialog-foot">
            <span className="cat-dialog-hint">
              将生成 <code>{file}#{group || "group"}</code> 草稿，尚未提交
            </span>
            <DialogClose asChild>
              <button type="button" className="cat-btn cat-btn-outline">
                取消
              </button>
            </DialogClose>
            <button type="submit" className="cat-btn cat-btn-primary">
              创建草稿
            </button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
