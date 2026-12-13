/**
 * 数据通道的刷新入口与失败提示。
 *
 * 用例页、数据页、运行中心共用同一对组件：刷新是全局操作，视觉与文案
 * 不应有第二套说法。
 */

import { AlertTriangleIcon, RefreshCwIcon, XIcon } from "lucide-react"
import { cn } from "cn"

import type { WorkspaceErrorCode, WorkspaceFailure } from "../types"

export type WorkspaceRefreshButtonProps = {
  refreshing: boolean
  disabled?: boolean
  onRefresh: () => void
}

const HINTS: Record<WorkspaceErrorCode, string> = {
  E_NO_PROVIDER: "需要 Tauri 窗口 + autotest-core sidecar",
  E_IO: "检查 engine/.venv、目录读权限或文件是否被占用",
  E_PARSE: "先修掉对应文件的语法错误再重试",
  E_SCHEMA: "数据形状与页面不兼容，需同步更新两侧",
  E_TIMEOUT: "可缩小扫描范围，或等当前运行结束后再试",
  E_BUSY: "等当前扫描结束即可",
  E_NOT_FOUND: "文件可能已被删除，刷新后会同步",
  E_NOT_DIR: "路径不是目录",
  E_OUTSIDE_ROOT: "只允许读取项目内的文件",
  E_TOO_LARGE: "文件超过读取上限",
  E_BINARY: "二进制文件不能按文本预览",
  E_INVALID_PATH: "路径非法",
  E_UNSUPPORTED: "当前引擎不支持这个操作",
  E_UNSUPPORTED_FILTER: "引擎清单没有声明这个过滤器",
  E_RESULTS: "结果文件无法解析；确认格式与清单声明一致",
  E_WORKSPACE_CLOSED: "工作区已关闭，重新打开后会恢复",
  E_PROJECT_NOT_FOUND: "项目目录不存在，检查项目配置里的根路径",
  E_PROJECT_INVALID: "项目根不是目录，或 engineRoot 非法",
  E_ENGINE_NOT_FOUND: "项目里没有可用的引擎",
  E_ENGINE_SCHEMA: "引擎清单不合法，修好后再打开项目",
  E_ENGINE_PATH: "引擎包路径非法",
  E_ENGINE_PROTOCOL: "适配器协议不匹配，检查引擎版本",
  E_ENGINE_UNAVAILABLE: "引擎已安装但当前不可用",
  E_ENGINE_TIMEOUT: "分析超时；缩小范围或提升引擎超时上限",
  E_ENGINE_CRASH: "引擎进程异常退出；详见引擎日志",
  E_UNTRUSTED: "引擎未受信任：重启应用（或重新打开项目）后才能分析/运行/编辑",
  E_TOOLCHAIN: "运行环境不完整：检查解释器与依赖",
  E_READONLY: "该路径只读（引擎包或缓存目录）",
  E_NOT_AUTHORABLE: "该根不允许写入：只有 authoring 声明的根可编辑",
  E_CONFLICT: "文件已被外部修改，重新读取后再保存",
  E_GIT_FAILED: "Git 读取失败；确认项目在仓库内",
  E_RUN_NOT_FOUND: "运行任务不存在或已清理",
  E_RUN_BUSY: "已有运行在进行，等结束后再试",
  E_CANCELED: "操作已取消",
  E_STALE: "文件在计算期间变化，已自动重算",
  E_UNKNOWN: "查看引擎日志后重试；旧数据仍然可用",
}

export function WorkspaceRefreshButton({
  refreshing,
  disabled = false,
  onRefresh,
}: WorkspaceRefreshButtonProps) {
  return (
    <span className="flex shrink-0 items-center border-l border-border pl-1.5">
      <button
        type="button"
        onClick={onRefresh}
        disabled={refreshing || disabled}
        aria-busy={refreshing}
        title="重新扫描用例与测试数据（Ctrl+Shift+R）"
        className="inline-flex h-[30px] shrink-0 items-center gap-1.5 rounded-md border border-border bg-background px-2 text-xs whitespace-nowrap text-foreground/80 shadow-xs transition-colors hover:border-muted-foreground/40 hover:bg-muted/60 disabled:cursor-not-allowed disabled:opacity-60"
      >
        <RefreshCwIcon
          className={cn("size-3.5 text-muted-foreground", refreshing && "animate-spin")}
          aria-hidden="true"
        />
        {refreshing ? "扫描中" : "重新扫描"}
      </button>
    </span>
  )
}

export type WorkspaceErrorBarProps = {
  failure: WorkspaceFailure
  onRetry: () => void
  onDismiss: () => void
}

/** 失败提示条：旧数据仍在页面上，这里只解释「这次扫描为什么没成」。 */
export function WorkspaceErrorBar({
  failure,
  onRetry,
  onDismiss,
}: WorkspaceErrorBarProps) {
  const hint = HINTS[failure.code] ?? "稍后重试；旧数据仍然可用"

  return (
    <div
      role="alert"
      className="flex flex-none items-start gap-2 border-b border-border bg-destructive/5 py-1.5 pr-2 pl-3"
      style={{ boxShadow: "inset 3px 0 0 0 var(--destructive)" }}
    >
      <AlertTriangleIcon
        className="mt-0.5 size-3.5 shrink-0 text-destructive"
        aria-hidden="true"
      />
      <div className="min-w-0 flex-1">
        <div className="truncate text-xs font-medium text-foreground">
          {failure.message}
        </div>
        <div className="truncate text-[11px] text-muted-foreground">
          {hint}
          {failure.detail ? ` · ${failure.detail}` : ""}
        </div>
      </div>
      <button
        type="button"
        onClick={onRetry}
        className="inline-flex h-[24px] shrink-0 items-center rounded border border-border bg-background px-2 text-xs text-foreground/80 transition-colors hover:bg-muted"
      >
        重试
      </button>
      <button
        type="button"
        onClick={onDismiss}
        aria-label="关闭错误提示"
        className="inline-flex size-[24px] shrink-0 items-center justify-center rounded text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
      >
        <XIcon className="size-3.5" aria-hidden="true" />
      </button>
    </div>
  )
}
