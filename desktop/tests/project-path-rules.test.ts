/**
 * 项目路径配置规则的纯逻辑单测。
 *
 * 运行：`npm run test:projects`（Node 24 原生类型剥离，不依赖 vitest）。
 * 这些用例只覆盖领域层，不启动 React / 浏览器 / Tauri。
 */

import assert from "node:assert/strict"
import test from "node:test"

import {
  MAX_PATHS_PER_KIND,
  MAX_PROJECTS,
  PROJECT_CONFIG_SCHEMA_VERSION,
  filterProjectPaths,
  normalizeInspection,
  normalizePathValue,
  normalizeProjectRootValue,
  pathIdentity,
  pathValueError,
  primaryDetectionTags,
  sanitizeDocument,
  validatePathInput,
  validateProjectInput,
} from "../src/features/projects/lib/project-path-rules.ts"
import type {
  PathInspection,
  Project,
  ProjectPath,
} from "../src/features/projects/lib/project-path-rules.ts"

const NOW = "2026-01-01T00:00:00.000Z"

function makeProject(overrides: Partial<Project> = {}): Project {
  return {
    id: "prj_demo",
    name: "demo",
    rootPath: ".",
    description: "",
    createdAt: NOW,
    updatedAt: NOW,
    paths: [],
    ...overrides,
  }
}

function makeCodePath(overrides: Partial<ProjectPath> = {}): ProjectPath {
  return {
    id: "path_code",
    projectId: "prj_demo",
    kind: "code",
    name: "引擎源码",
    path: "engine/src",
    basePath: "",
    description: "",
    enabled: true,
    createdAt: NOW,
    updatedAt: NOW,
    ...overrides,
  }
}

function makeInspection(
  overrides: Partial<PathInspection> = {}
): PathInspection {
  return {
    status: "ok",
    checkedAt: NOW,
    resolvedPath: "E:/repo/engine/src",
    exists: true,
    isDirectory: true,
    fileCount: 12,
    truncated: false,
    languages: [
      { id: "python", label: "Python", fileCount: 12, evidence: ["app.py"] },
    ],
    frameworks: [],
    dataFormats: [],
    warnings: [],
    message: "识别到 Python",
    ...overrides,
  }
}

test("normalizePathValue 统一分隔符、折叠空段并保留盘符根", () => {
  assert.equal(normalizePathValue(" .\\engine\\src\\ "), "engine/src")
  assert.equal(normalizePathValue("C:\\repo\\src\\"), "C:/repo/src")
  assert.equal(normalizePathValue("//server/share/"), "//server/share")
  assert.equal(normalizePathValue("a//b/./c"), "a/b/c")
  assert.equal(normalizePathValue("C:/"), "C:/")
  assert.equal(normalizePathValue("/"), "/")
  assert.equal(normalizePathValue("."), ".")
  assert.equal(normalizePathValue("./"), ".")
  assert.equal(normalizePathValue(""), "")
})

test("pathIdentity 对大小写与分隔符不敏感", () => {
  assert.equal(pathIdentity("C:\\Repo\\Src\\"), pathIdentity("c:/repo/src"))
  assert.equal(pathIdentity("engine\\src"), pathIdentity("ENGINE/SRC/"))
})

test("normalizeProjectRootValue 允许用 . 表示当前工作区", () => {
  assert.equal(normalizeProjectRootValue("."), ".")
  assert.equal(normalizeProjectRootValue("./"), ".")
  assert.equal(normalizeProjectRootValue(".\\"), ".")
  assert.equal(normalizeProjectRootValue("C:\\repo"), "C:/repo")
  assert.equal(normalizeProjectRootValue(""), "")
})

test("pathValueError 拒绝越界、根目录、非法字符与超长路径", () => {
  assert.equal(pathValueError("engine/src"), null)
  assert.equal(pathValueError("C:/repo"), null)
  assert.equal(pathValueError("/repo"), null)
  assert.equal(pathValueError("//server/share"), null)
  assert.equal(pathValueError("."), null)

  assert.match(pathValueError("") ?? "", /不能为空/)
  assert.match(pathValueError("../secret") ?? "", /\.\./)
  assert.match(pathValueError("a/../b") ?? "", /\.\./)
  assert.match(pathValueError("/") ?? "", /根目录/)
  assert.match(pathValueError("C:/") ?? "", /根目录/)
  assert.match(pathValueError("bad<name") ?? "", /不能包含/)
  assert.match(pathValueError("C:/a:b") ?? "", /冒号/)
  assert.match(pathValueError("src\nfile") ?? "", /控制字符/)
  assert.match(pathValueError(`a/${"x".repeat(1024)}`) ?? "", /1024/)
})

test("validateProjectInput 规范化并校验项目字段", () => {
  const ok = validateProjectInput(
    { name: "  Demo  ", rootPath: " . ", description: " 说明 " },
    []
  )
  assert.equal(ok.ok, true)
  if (ok.ok) {
    assert.deepEqual(ok.value, {
      name: "Demo",
      rootPath: ".",
      description: "说明",
    })
  }

  const missingName = validateProjectInput({ name: " ", rootPath: "." }, [])
  assert.equal(missingName.ok, false)
  if (!missingName.ok) assert.match(missingName.errors.name, /项目名称/)

  const missingRoot = validateProjectInput({ name: "demo", rootPath: "" }, [])
  assert.equal(missingRoot.ok, false)
  if (!missingRoot.ok) assert.match(missingRoot.errors.rootPath, /根路径/)

  const escape = validateProjectInput(
    { name: "demo", rootPath: "../outside" },
    []
  )
  assert.equal(escape.ok, false)
  if (!escape.ok) assert.match(escape.errors.rootPath, /\.\./)
})

test("validateProjectInput 查重不区分大小写，编辑自身不冲突", () => {
  const existing = makeProject({ name: "Demo" })

  const duplicate = validateProjectInput(
    { name: "demo", rootPath: "." },
    [existing]
  )
  assert.equal(duplicate.ok, false)
  if (!duplicate.ok) assert.match(duplicate.errors.name, /同名/)

  const self = validateProjectInput(
    { name: "demo", rootPath: "." },
    [existing],
    existing.id
  )
  assert.equal(self.ok, true)
})

test("validateProjectInput 限制项目数量与说明长度", () => {
  const tooMany = Array.from({ length: MAX_PROJECTS }, (_, index) =>
    makeProject({ id: `prj_${index}`, name: `p${index}` })
  )
  const result = validateProjectInput({ name: "new", rootPath: "." }, tooMany)
  assert.equal(result.ok, false)
  if (!result.ok) assert.match(result.errors._form, /最多/)

  const longDescription = validateProjectInput(
    { name: "new", rootPath: ".", description: "x".repeat(201) },
    []
  )
  assert.equal(longDescription.ok, false)
  if (!longDescription.ok) assert.match(longDescription.errors.description, /200/)
})

test("validatePathInput 只校验路径数据，项目内查重", () => {
  const project = makeProject({ paths: [makeCodePath()] })

  const ok = validatePathInput(
    {
      kind: "code",
      name: "另一个源码目录",
      path: "./desktop/src/",
      enabled: false,
    },
    project
  )
  assert.equal(ok.ok, true)
  if (ok.ok) {
    assert.equal(ok.value.path, "desktop/src")
    assert.equal(ok.value.enabled, false)
    assert.equal(ok.value.kind, "code")
    assert.ok(!("language" in ok.value), "不再有人工填写的语言字段")
  }

  const duplicateName = validatePathInput(
    { kind: "code", name: "引擎源码", path: "engine/other" },
    project
  )
  assert.equal(duplicateName.ok, false)
  if (!duplicateName.ok) assert.match(duplicateName.errors.name, /名称重复/)

  const duplicatePath = validatePathInput(
    { kind: "code", name: "重复路径", path: "ENGINE\\SRC\\" },
    project
  )
  assert.equal(duplicatePath.ok, false)
  if (!duplicatePath.ok) assert.match(duplicatePath.errors.path, /相同/)

  const self = validatePathInput(
    { kind: "code", name: "引擎源码", path: "engine/src" },
    project,
    "path_code"
  )
  assert.equal(self.ok, true)
})

test("validatePathInput 允许不同类型指向同一路径", () => {
  const project = makeProject({
    paths: [
      makeCodePath(),
      makeCodePath({
        id: "path_data",
        kind: "testData",
        name: "数据目录",
        path: "engine/src",
      }),
    ],
  })

  const result = validatePathInput(
    { kind: "testCase", name: "用例目录", path: "ENGINE/SRC" },
    project
  )
  assert.equal(result.ok, true)
})

test("validatePathInput 拒绝越界路径与未知类型", () => {
  const project = makeProject()

  const escape = validatePathInput(
    { kind: "code", name: "越界", path: "../outside" },
    project
  )
  assert.equal(escape.ok, false)
  if (!escape.ok) assert.match(escape.errors.path, /\.\./)

  const unknown = validatePathInput(
    { kind: "unknown" as never, name: "未知", path: "src" },
    project
  )
  assert.equal(unknown.ok, false)
})

test("validatePathInput 限制单个项目下每种路径数量", () => {
  const paths: ProjectPath[] = Array.from(
    { length: MAX_PATHS_PER_KIND },
    (_, index) =>
      makeCodePath({
        id: `path_${index}`,
        name: `源码 ${index}`,
        path: `src/${index}`,
      })
  )
  const project = makeProject({ paths })

  const result = validatePathInput(
    { kind: "code", name: "再来一条", path: "src/extra" },
    project
  )
  assert.equal(result.ok, false)
  if (!result.ok) assert.match(result.errors._form, /最多/)
})

test("validatePathInput 支持独立基准并识别解析后重复", () => {
  const project = makeProject({ rootPath: "C:/repo" })

  const ok = validatePathInput(
    {
      kind: "testData",
      name: "共享数据",
      path: "fixtures",
      basePath: "D:/shared",
    },
    project
  )
  assert.equal(ok.ok, true)
  if (ok.ok) assert.equal(ok.value.basePath, "D:/shared")

  const badBase = validatePathInput(
    { kind: "code", name: "源码", path: "src", basePath: "../outside" },
    project
  )
  assert.equal(badBase.ok, false)
  if (!badBase.ok) assert.match(badBase.errors.basePath, /绝对路径/)

  const existing = makeCodePath({
    id: "path_shared",
    kind: "testData",
    name: "共享",
    path: "fixtures",
    basePath: "D:/shared",
  })
  const withExisting = makeProject({
    rootPath: "C:/repo",
    paths: [existing],
  })

  const duplicate = validatePathInput(
    {
      kind: "testData",
      name: "绝对写法",
      path: "D:/shared/fixtures",
      basePath: "",
    },
    withExisting
  )
  assert.equal(duplicate.ok, false)
  if (!duplicate.ok) assert.match(duplicate.errors.path, /相同/)

  const another = validatePathInput(
    {
      kind: "testData",
      name: "另一个基准",
      path: "fixtures",
      basePath: "E:/shared",
    },
    withExisting
  )
  assert.equal(another.ok, true)
})

test("sanitizeDocument 对非法基准目录回退为项目根", () => {
  const raw = {
    schemaVersion: PROJECT_CONFIG_SCHEMA_VERSION,
    activeProjectId: "prj_demo",
    projects: [
      {
        id: "prj_demo",
        name: "demo",
        rootPath: "C:/repo",
        paths: [
          {
            id: "path_bad_base",
            kind: "code",
            name: "相对基准",
            path: "src",
            basePath: "../shared",
          },
        ],
      },
    ],
  }

  const { document, warnings } = sanitizeDocument(raw, NOW)
  assert.equal(document.projects[0].paths[0].basePath, "")
  assert.ok(warnings.some((warning) => /基准目录/.test(warning)))
})

test("sanitizeDocument 对非对象 / 未知版本回退为空文档", () => {
  const notObject = sanitizeDocument([], NOW)
  assert.equal(notObject.document.projects.length, 0)
  assert.ok(notObject.warnings.length > 0)

  const badVersion = sanitizeDocument(
    { schemaVersion: 99, projects: [] },
    NOW
  )
  assert.equal(badVersion.document.projects.length, 0)
  assert.match(badVersion.warnings[0], /版本/)
})

test("sanitizeDocument 把 v1 路径升级为 v2，丢弃手工语言字段", () => {
  const raw = {
    schemaVersion: 1,
    activeProjectId: "prj_demo",
    projects: [
      {
        id: "prj_demo",
        name: "demo",
        rootPath: ".",
        paths: [
          {
            id: "path_code",
            kind: "code",
            name: "源码",
            path: "engine/src",
            language: "python",
            format: "yaml",
            framework: "pytest",
          },
        ],
      },
    ],
  }

  const { document, warnings } = sanitizeDocument(raw, NOW)
  assert.equal(document.schemaVersion, PROJECT_CONFIG_SCHEMA_VERSION)
  assert.equal(document.projects[0].paths.length, 1)
  const path = document.projects[0].paths[0]
  assert.equal(path.kind, "code")
  assert.ok(!("language" in path))
  assert.ok(!("format" in path))
  assert.ok(!("framework" in path))
  assert.ok(warnings.some((warning) => /v1/.test(warning)))
})

test("sanitizeDocument 修复 projectId、补 activeProjectId 并保留合法路径", () => {
  const raw = {
    schemaVersion: PROJECT_CONFIG_SCHEMA_VERSION,
    activeProjectId: "missing",
    projects: [
      {
        id: "prj_demo",
        name: "demo",
        rootPath: ".",
        description: "",
        createdAt: NOW,
        updatedAt: NOW,
        paths: [
          {
            id: "path_code",
            projectId: "prj_other",
            kind: "code",
            name: "源码",
            path: "engine/src",
            enabled: true,
            createdAt: NOW,
            updatedAt: NOW,
          },
        ],
      },
    ],
  }

  const { document, warnings } = sanitizeDocument(raw, NOW)
  assert.equal(document.activeProjectId, "prj_demo")
  assert.equal(document.projects[0].paths[0].projectId, "prj_demo")
  assert.equal(document.projects[0].paths[0].kind, "code")
  assert.ok(warnings.some((warning) => /projectId/.test(warning)))
})

test("sanitizeDocument 丢弃重复 id / 同类型重复路径，不同类型可共存", () => {
  const raw = {
    schemaVersion: PROJECT_CONFIG_SCHEMA_VERSION,
    activeProjectId: "prj_demo",
    projects: [
      {
        id: "prj_demo",
        name: "demo",
        rootPath: ".",
        paths: [
          {
            id: "path_1",
            kind: "code",
            name: "源码 A",
            path: "engine/src",
          },
          {
            id: "path_1",
            kind: "code",
            name: "源码 B",
            path: "engine/other",
          },
          {
            id: "path_2",
            kind: "code",
            name: "源码 C",
            path: "ENGINE/SRC",
          },
          {
            id: "path_3",
            kind: "testData",
            name: "数据",
            path: "engine/src",
          },
        ],
      },
    ],
  }

  const { document } = sanitizeDocument(raw, NOW)
  const paths = document.projects[0].paths
  assert.deepEqual(
    paths.map((path) => path.id),
    ["path_1", "path_3"]
  )
  assert.equal(paths[1].kind, "testData")
})

test("sanitizeDocument 丢弃越界路径", () => {
  const raw = {
    schemaVersion: PROJECT_CONFIG_SCHEMA_VERSION,
    activeProjectId: "prj_demo",
    projects: [
      {
        id: "prj_demo",
        name: "demo",
        rootPath: ".",
        paths: [
          {
            id: "path_bad",
            kind: "code",
            name: "越界",
            path: "../outside",
          },
          {
            id: "path_ok",
            kind: "code",
            name: "源码",
            path: "src",
          },
        ],
      },
    ],
  }

  const { document, warnings } = sanitizeDocument(raw, NOW)
  assert.equal(document.projects[0].paths.length, 1)
  assert.equal(document.projects[0].paths[0].id, "path_ok")
  assert.ok(warnings.some((warning) => /无效/.test(warning)))
})

test("sanitizeDocument 为重名项目自动改名", () => {
  const raw = {
    schemaVersion: PROJECT_CONFIG_SCHEMA_VERSION,
    activeProjectId: "prj_a",
    projects: [
      { id: "prj_a", name: "Demo", rootPath: ".", paths: [] },
      { id: "prj_b", name: "demo", rootPath: ".", paths: [] },
    ],
  }

  const { document, warnings } = sanitizeDocument(raw, NOW)
  assert.equal(document.projects[0].name, "Demo")
  assert.equal(document.projects[1].name, "demo (2)")
  assert.ok(warnings.some((warning) => /重复/.test(warning)))
})

test("sanitizeDocument 为缺失名称 / 根路径的项目兜底", () => {
  const raw = {
    schemaVersion: PROJECT_CONFIG_SCHEMA_VERSION,
    activeProjectId: null,
    projects: [
      {
        id: "prj_demo",
        name: "   ",
        rootPath: "",
        paths: [],
      },
    ],
  }

  const { document, warnings } = sanitizeDocument(raw, NOW)
  assert.match(document.projects[0].name, /未命名项目/)
  assert.equal(document.projects[0].rootPath, ".")
  assert.equal(document.activeProjectId, "prj_demo")
  assert.ok(warnings.some((warning) => /缺少名称/.test(warning)))
  assert.ok(warnings.some((warning) => /缺少根路径/.test(warning)))
})

test("normalizeInspection 收窄 IPC 结果并保留标签证据", () => {
  const inspection = normalizeInspection(
    {
      status: "ok",
      resolvedPath: "E:/repo/engine/src",
      exists: true,
      isDirectory: true,
      fileCount: 12,
      truncated: false,
      languages: [
        {
          id: "python",
          label: "Python",
          fileCount: 12,
          evidence: ["app.py", "core/config.py"],
        },
        { id: "", label: "坏标签", fileCount: 1, evidence: [] },
      ],
      frameworks: [
        { id: "pytest", label: "pytest", fileCount: 3, evidence: [] },
      ],
      dataFormats: [
        { id: "yaml", label: "YAML", fileCount: 2, evidence: ["data/a.yaml"] },
      ],
      warnings: ["目录内容较多"],
      message: "识别到 Python、pytest",
    },
    NOW
  )

  assert.ok(inspection)
  assert.equal(inspection.status, "ok")
  assert.equal(inspection.checkedAt, NOW)
  assert.equal(inspection.languages.length, 1)
  assert.equal(inspection.languages[0].id, "python")
  assert.deepEqual(inspection.languages[0].evidence, [
    "app.py",
    "core/config.py",
  ])
  assert.equal(inspection.frameworks[0].id, "pytest")
  assert.equal(inspection.dataFormats[0].id, "yaml")
  assert.equal(inspection.warnings.length, 1)
})

test("normalizeInspection 对非法状态返回 null，对缺字段做兜底", () => {
  assert.equal(normalizeInspection({ status: "unknown" }, NOW), null)
  assert.equal(normalizeInspection(null, NOW), null)

  const inspection = normalizeInspection(
    { status: "warning", message: "未发现数据文件" },
    NOW
  )
  assert.ok(inspection)
  assert.equal(inspection.exists, false)
  assert.equal(inspection.fileCount, 0)
  assert.deepEqual(inspection.languages, [])
  assert.equal(inspection.message, "未发现数据文件")
})

test("primaryDetectionTags 按路径类型选择对应标签", () => {
  const inspection = makeInspection({
    languages: [{ id: "python", label: "Python", fileCount: 5, evidence: [] }],
    frameworks: [{ id: "pytest", label: "pytest", fileCount: 3, evidence: [] }],
    dataFormats: [{ id: "yaml", label: "YAML", fileCount: 2, evidence: [] }],
  })

  assert.equal(primaryDetectionTags("code", inspection)[0].id, "python")
  assert.equal(primaryDetectionTags("testCase", inspection)[0].id, "pytest")
  assert.equal(primaryDetectionTags("testData", inspection)[0].id, "yaml")
  assert.deepEqual(primaryDetectionTags("code", null), [])
})

test("filterProjectPaths 按识别状态筛选，不把停用路径算作待检测", () => {
  const paths: ProjectPath[] = [
    makeCodePath({ id: "path_ok", name: "已识别源码" }),
    makeCodePath({ id: "path_warn", name: "异常数据", kind: "testData" }),
    makeCodePath({ id: "path_pending", name: "待检测用例", kind: "testCase" }),
    makeCodePath({ id: "path_off", name: "停用源码", enabled: false }),
  ]
  const inspections: Record<string, PathInspection> = {
    path_ok: makeInspection({ status: "ok" }),
    path_warn: makeInspection({ status: "warning", message: "未发现数据文件" }),
  }

  assert.deepEqual(
    filterProjectPaths(paths, inspections, { status: "detected" }).map(
      (path) => path.id
    ),
    ["path_ok"]
  )
  assert.deepEqual(
    filterProjectPaths(paths, inspections, { status: "issues" }).map(
      (path) => path.id
    ),
    ["path_warn"]
  )
  assert.deepEqual(
    filterProjectPaths(paths, inspections, { status: "pending" }).map(
      (path) => path.id
    ),
    ["path_pending"]
  )
  assert.deepEqual(
    filterProjectPaths(paths, inspections, { status: "disabled" }).map(
      (path) => path.id
    ),
    ["path_off"]
  )
  assert.equal(filterProjectPaths(paths, inspections).length, 4)
})

test("filterProjectPaths 搜索名称、路径、说明与识别标签", () => {
  const paths: ProjectPath[] = [
    makeCodePath({
      id: "path_code",
      name: "引擎源码",
      path: "engine/src",
      description: "核心模块",
    }),
    makeCodePath({
      id: "path_data",
      name: "回归数据",
      path: "engine/test_data",
      kind: "testData",
    }),
  ]
  const inspections: Record<string, PathInspection> = {
    path_code: makeInspection({
      status: "ok",
      frameworks: [
        { id: "pytest", label: "pytest", fileCount: 2, evidence: [] },
      ],
    }),
    path_data: makeInspection({
      status: "warning",
      message: "未发现数据文件",
      languages: [],
      frameworks: [],
      dataFormats: [],
    }),
  }

  assert.deepEqual(
    filterProjectPaths(paths, inspections, { query: "PYTHON" }).map(
      (path) => path.id
    ),
    ["path_code"]
  )
  assert.deepEqual(
    filterProjectPaths(paths, inspections, { query: "pytest" }).map(
      (path) => path.id
    ),
    ["path_code"]
  )
  assert.deepEqual(
    filterProjectPaths(paths, inspections, { query: "核心" }).map(
      (path) => path.id
    ),
    ["path_code"]
  )
  assert.deepEqual(
    filterProjectPaths(paths, inspections, { query: "test_data" }).map(
      (path) => path.id
    ),
    ["path_data"]
  )
  assert.deepEqual(
    filterProjectPaths(paths, inspections, { query: "未发现" }).map(
      (path) => path.id
    ),
    ["path_data"]
  )
  assert.deepEqual(
    filterProjectPaths(paths, inspections, { query: "不存在" }),
    []
  )
})
