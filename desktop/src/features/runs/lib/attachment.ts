/**
 * 按需读取运行附件。
 *
 * 账本里只存附件元信息；图片/二进制在用户点开时才通过 `run.attachment` 读原
 * 文件（`reference` 模式由 sidecar 按账本记录的目录回落）。没有 runId 的旧运行
 * 无法读取，调用方显示「无法预览」。
 */

import { runAttachment, type AttachmentData } from "@/features/workspace/client"

export type { AttachmentData }

/** 读取一次运行的附件；失败或没有数据通道时返回 null。 */
export async function loadRunAttachment(
  runId: string | null,
  source: string
): Promise<AttachmentData | null> {
  if (!runId || !source) return null
  try {
    const payload = await runAttachment(runId, source)
    return payload?.base64 ? payload : null
  } catch {
    return null
  }
}

export function attachmentDataUrl(data: AttachmentData): string {
  const mime = data.mime || "application/octet-stream"
  return `data:${mime};base64,${data.base64}`
}

/** 把 base64 附件解码成文本；二进制内容按 UTF-8 尽力解码。 */
export function decodeAttachmentText(data: AttachmentData): string {
  const binary = atob(data.base64)
  const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0))
  return new TextDecoder().decode(bytes)
}
