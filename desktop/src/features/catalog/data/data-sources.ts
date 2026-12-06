import type { DataSourceFilter, DataSourceKey } from "../types"

/**
 * 数据来源环境。
 *
 * 值来自 `engine/environments/*.yaml`（base 是共享基础配置，不是运行目标）。
 * 真实业务里同一份 YAML 可能只在某个库里有对应数据，所以页面把环境保留为
 * 「数据来源」维度：切换环境 = 看该环境可取的测试数据，而不是伪造版本/基线。
 */
export interface DataSourceMeta {
  key: DataSourceKey
  label: string
  /** 业务名，用于 tooltip 与详情。 */
  name: string
  host: string
  config: string
  /** prod 只读、且禁止 UI 自动化。 */
  write: boolean
  note: string
}

export const DATA_SOURCES: DataSourceMeta[] = [
  {
    key: "beta",
    label: "beta",
    name: "测试环境",
    host: "api-dev.example.com",
    config: "engine/environments/beta.yaml",
    write: true,
    note: "可写 · 新建数据默认落在这里",
  },
  {
    key: "alpha",
    label: "alpha",
    name: "预发环境",
    host: "api-staging.example.com",
    config: "engine/environments/alpha.yaml",
    write: true,
    note: "可写 · 接近生产的回归数据",
  },
  {
    key: "prod",
    label: "prod",
    name: "生产环境",
    host: "api.example.com",
    config: "engine/environments/prod.yaml",
    write: false,
    note: "只读 · 禁止 UI 自动化，仅限读取接口数据",
  },
]

export const SOURCE_LABEL: Record<DataSourceFilter, string> = {
  all: "全部",
  beta: "beta",
  alpha: "alpha",
  prod: "prod",
}

export const SOURCE_NAME: Record<DataSourceKey, string> = {
  beta: "测试",
  alpha: "预发",
  prod: "生产",
}

export function sourceOf(key: DataSourceKey): DataSourceMeta {
  return DATA_SOURCES.find((item) => item.key === key) ?? DATA_SOURCES[0]
}
