import type {
  DataGroup,
  ParamRow,
  TestBinding,
} from "../types"
import { gitStateOf } from "../../git/lib/git-assets"
import { analyzeGroup } from "../lib/data-issues"
import type { RawBinding, RawDataGroup } from "../../snapshot/types"
import type { GitFileState } from "../../git/types"

/**
 * 只读索引快照。
 *
 * 内容与 `engine/test_data/test_cases/*.yaml` 一致（4 个文件 / 9 个 group /
 * 19 条参数行），绑定关系取自 `engine/tests/api/test_example.py` 的
 * `@pytest.mark.yaml_data`。这里保留的是**构建期**的那一份；运行期刷新由
 * `reload_snapshot` 命令返回同样形状的数据，两者走同一个派生函数。
 */

type RawGroup = RawDataGroup
type BindingSeed = RawBinding

const DEFAULT_GROUPS: RawGroup[] = [
  {
    file: "api_user_cases.yaml",
    group: "create_user",
    position: 1,
    form: "list",
    desc: "创建用户：成功 / 缺 email / 密码过短；断言状态码、字段与 JSON Schema。",
    sources: ["beta", "alpha"],
    bindings: [
      {
        testFile: "tests/api/test_example.py",
        className: "TestCreateUserDataDriven",
        testName: "test_create_user_from_yaml",
        markerLine: 102,
        params: [
          "request_data",
          "expected_status",
          "desc",
          "expected_fields",
          "expected_field_contains",
          "expected_field_exists",
          "schema_validation",
        ],
        fixtures: ["api_client"],
      },
    ],
    rows: [
      {
        desc: "创建用户成功（最小必填字段）",
        request_data: {
          username: "yaml_user_001",
          email: "yaml_001@example.com",
          password: "Yaml@123456",
        },
        expected_status: 201,
        expected_fields: {
          username: "yaml_user_001",
          email: "yaml_001@example.com",
        },
        expected_field_contains: null,
        expected_field_exists: "id",
        schema_validation: true,
      },
      {
        desc: "缺少 email 应返回 400",
        request_data: {
          username: "yaml_user_002",
          password: "Yaml@123456",
        },
        expected_status: 400,
        expected_fields: null,
        expected_field_contains: { error: "email" },
        expected_field_exists: null,
        schema_validation: false,
      },
      {
        desc: "密码过短应返回 422",
        request_data: {
          username: "yaml_user_003",
          email: "yaml_003@example.com",
          password: "123",
        },
        expected_status: 422,
        expected_fields: null,
        expected_field_contains: { error: "password" },
        expected_field_exists: null,
        schema_validation: false,
      },
    ],
  },
  {
    file: "api_user_cases.yaml",
    group: "get_user",
    position: 2,
    form: "list",
    desc: "查询用户：存在的 id=1 与不存在的 id=999999；生产来源只读取真实用户。",
    sources: ["beta", "alpha", "prod"],
    bindings: [
      {
        testFile: "tests/api/test_example.py",
        className: "TestGetUserDataDriven",
        testName: "test_get_user_from_yaml",
        markerLine: 160,
        params: ["user_id", "expected_status", "desc", "expected_fields"],
        fixtures: ["api_client"],
      },
    ],
    rows: [
      {
        desc: "查询存在的用户",
        user_id: 1,
        expected_status: 200,
        expected_fields: { id: 1 },
      },
      {
        desc: "查询不存在的用户应返回 404",
        user_id: 999999,
        expected_status: 404,
        expected_fields: null,
      },
    ],
  },
  {
    file: "api_user_cases.yaml",
    group: "update_user",
    position: 3,
    form: "list",
    desc: "更新邮箱：成功 / 非法邮箱 / 用户不存在；需要认证 token。",
    sources: ["beta", "alpha"],
    bindings: [
      {
        testFile: "tests/api/test_example.py",
        className: "TestUpdateUserDataDriven",
        testName: "test_update_user_from_yaml",
        markerLine: 181,
        params: [
          "user_id",
          "update_data",
          "expected_status",
          "desc",
          "expected_fields",
        ],
        fixtures: ["api_client", "auth_token"],
      },
    ],
    rows: [
      {
        desc: "更新邮箱成功",
        user_id: 1,
        update_data: { email: "updated_001@example.com" },
        expected_status: 200,
        expected_fields: { email: "updated_001@example.com" },
      },
      {
        desc: "邮箱格式非法应返回 400",
        user_id: 1,
        update_data: { email: "not-an-email" },
        expected_status: 400,
        expected_fields: null,
      },
      {
        desc: "更新不存在的用户应返回 404",
        user_id: 999999,
        update_data: { email: "nobody@example.com" },
        expected_status: 404,
        expected_fields: null,
      },
    ],
  },
  {
    file: "login/login_cases.yaml",
    group: "valid_login",
    position: 1,
    form: "mapping",
    desc: "登录 happy path；单条 mapping，加载器会归一成 1 条参数。",
    sources: ["beta", "prod"],
    bindings: [],
    rows: [
      { id: "happy_path", username: "alice", password: "secure123", expected: 200 },
    ],
  },
  {
    file: "login/login_cases.yaml",
    group: "invalid_cases",
    position: 2,
    form: "list",
    desc: "空密码 / 错密码两种登录失败场景。",
    sources: ["beta"],
    bindings: [],
    rows: [
      { id: "empty_password", username: "bob", password: "", expected: 401 },
      { id: "wrong_password", username: "charlie", password: "wrong", expected: 401 },
    ],
  },
  {
    file: "login/login_page.yaml",
    group: "login_page_case",
    position: 1,
    form: "list",
    desc: "登录页表单校验：用户名为空应提示，正常输入不应报错。",
    sources: ["beta"],
    bindings: [],
    rows: [
      { username: "", password: "password_", expected_error: "用户名不能为空" },
      { username: "new_username", password: "password_", expected_error: null },
    ],
  },
  {
    file: "login/login_page.yaml",
    group: "llm_model_case",
    position: 2,
    form: "list",
    desc: "LLM 抽取期望：空输入无实体，中文句子抽人物与公司关系。",
    sources: ["beta", "alpha"],
    bindings: [],
    rows: [
      {
        input_text: "",
        expected_entities: [],
        expected_relations: [],
        model: "llm-v3",
      },
      {
        input_text: "苹果公司由史蒂夫·乔布斯创立。",
        expected_entities: ["苹果公司", "史蒂夫·乔布斯"],
        expected_relations: [["史蒂夫·乔布斯", "创立", "苹果公司"]],
        model: "llm-v3",
      },
    ],
  },
  {
    file: "login/login_page.yaml",
    group: "llm_model",
    position: 3,
    form: "mapping",
    desc: "LLM 抽取的单条 mapping 版本，字段与 llm_model_case 相同。",
    sources: ["beta"],
    bindings: [],
    rows: [
      {
        input_text: "",
        expected_entities: [],
        expected_relations: [],
        model: "llm-v3",
      },
    ],
  },
  {
    file: "test_cases.yaml",
    group: "user_tests",
    position: 1,
    form: "list",
    desc: "早期登录演示数据：成功 / 失败 / 管理员三种账号。",
    sources: ["beta"],
    bindings: [],
    rows: [
      { id: "test_user_1", username: "test_user", password: "password123", expected_result: "success" },
      { id: "test_user_2", username: "invalid_user", password: "wrong_password", expected_result: "failure" },
      { id: "test_user_3", username: "admin", password: "admin123", expected_result: "success" },
    ],
  },
]

function toBinding(seed: BindingSeed, fields: string[]): TestBinding {
  const declared = new Set([...seed.params, ...seed.fixtures])
  return {
    ...seed,
    unusedFields: fields.filter((field) => !declared.has(field)),
  }
}

function toRows(group: string, rows: Record<string, unknown>[]): ParamRow[] {
  return rows.map((values, index) => {
    const label = String(values.desc ?? values.id ?? "").trim()
    return {
      id: `${group}#${index}`,
      index,
      label: label || `${group}_${index}`,
      values,
    }
  })
}

/** 构建数据页索引的输入；缺省用编译进 bundle 的生成文件。 */
export interface TestDataIndexInput {
  groups?: RawGroup[]
  /** 运行时快照的 Git 文件状态；缺省读模块内的生成快照。 */
  gitFiles?: Record<string, GitFileState>
}

export function createTestDataIndex(
  input: TestDataIndexInput = {}
): DataGroup[] {
  const groups = input.groups ?? DEFAULT_GROUPS
  return groups.map((raw) => {
    const fields = raw.fields ?? Object.keys(raw.rows[0] ?? {})
    const path = `engine/test_data/test_cases/${raw.file}`
    const base: DataGroup = {
      id: `${raw.file}#${raw.group}`,
      file: raw.file,
      path,
      group: raw.group,
      position: raw.position,
      form: raw.form,
      desc: raw.desc,
      rows: toRows(raw.group, raw.rows),
      fields,
      bindings: raw.bindings.map((seed) => toBinding(seed, fields)),
      issues: [],
      sources: raw.sources,
      git: gitStateOf(path, input.gitFiles),
    }
    return { ...base, issues: analyzeGroup(base) }
  })
}
