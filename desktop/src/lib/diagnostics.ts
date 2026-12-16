/**
 * 诊断包的用户动作：导出 → 复制到剪贴板。
 *
 * 保存失败时用户看到的是一句话，支持人员需要的是环境与日志；这个动作把两者
 * 接上：打包后的客户端没有控制台，日志只落盘，所以复制是唯一不依赖模型的
 * 交付方式。复制失败（无剪贴板权限）时退化成「已保存到 <路径>」。
 */

import { toast } from "sonner"

import { exportDiagnostics } from "@/lib/host"

export async function copyDiagnosticsBundle(): Promise<void> {
  try {
    const bundle = await exportDiagnostics()
    try {
      await navigator.clipboard.writeText(bundle.text)
      toast.success("诊断包已复制", { description: bundle.path })
    } catch {
      toast.success("诊断包已保存", { description: bundle.path })
    }
  } catch (error) {
    toast.error("导出诊断包失败", {
      description: error instanceof Error ? error.message : String(error),
    })
  }
}
