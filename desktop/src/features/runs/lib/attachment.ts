/**
 * 附件按需读取。
 *
 * 快照里只放附件元信息与文本内容：e2e 截图可能有几 MB，base64 内联会让每次
 * IPC 都跟着膨胀。图片在用户点开时才通过 sidecar 的 `run.attachment` 读原
 * 文件；非 Tauri 环境（单测、纯 Vite 预览）返回 null，调用方显示「无法预览」。
 */

import { readAttachment, type AttachmentData } from "@/features/workspace/client"

export type { AttachmentData }

/** 读取结果目录下的一个附件；失败或没有数据通道时返回 null。 */
export async function loadAttachmentData(
  dir: string,
  source: string
): Promise<AttachmentData | null> {
  if (!dir || !source) return null
  try {
    const payload = await readAttachment(dir, source)
    return payload?.base64 ? payload : null
  } catch {
    return null
  }
}

export function attachmentDataUrl(data: AttachmentData): string {
  const mime = data.mime || "application/octet-stream"
  return `data:${mime};base64,${data.base64}`
}
