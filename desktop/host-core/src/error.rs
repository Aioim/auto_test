//! Host-side error type.
//!
//! The WebView already speaks one failure vocabulary: `{code, message, data}`
//! with a stable `E_*` token (see `desktop/src/lib/host.ts`). The Rust host keeps
//! that shape so a migrated command fails exactly like the method it replaces.
//! Nothing here is adapter-specific; `AdapterError` converts into this type.

use serde::Serialize;
use serde_json::{json, Value};

/// One failure returned to the WebView.
#[derive(Debug, Clone, Serialize)]
pub struct HostError {
    pub code: String,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data: Option<Value>,
}

impl HostError {
    pub fn new(code: impl Into<String>, message: impl Into<String>) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
            data: None,
        }
    }

    pub fn with_detail(mut self, detail: impl Into<String>) -> Self {
        let detail = detail.into();
        let mut data = match self.data.take() {
            Some(Value::Object(map)) => map,
            _ => serde_json::Map::new(),
        };
        data.insert("detail".into(), Value::String(detail));
        self.data = Some(Value::Object(data));
        self
    }

    /// No engine/adapter is configured or the configured one cannot be found.
    pub fn no_provider(message: impl Into<String>) -> Self {
        Self::new("E_NO_PROVIDER", message)
    }

    /// A command argument is missing or has the wrong type.
    pub fn invalid_params(message: impl Into<String>) -> Self {
        Self::new("E_INVALID_PARAMS", message)
    }

    /// The host failed for a reason that has no more specific token.
    pub fn internal(message: impl Into<String>) -> Self {
        Self::new("E_INTERNAL", message)
    }

    /// A filesystem operation failed (kept for the fs phase).
    pub fn io(message: impl Into<String>) -> Self {
        Self::new("E_IO", message)
    }

    /// Serialize the error for tests and for code that logs it as JSON.
    pub fn to_value(&self) -> Value {
        let mut value = json!({ "code": self.code, "message": self.message });
        if let Some(data) = &self.data {
            value["data"] = data.clone();
        }
        value
    }
}

impl std::fmt::Display for HostError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(formatter, "{}: {}", self.code, self.message)
    }
}

impl std::error::Error for HostError {}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn serializes_to_the_frontend_shape() {
        let error = HostError::no_provider("没有配置适配器").with_detail("AUTOTEST_ADAPTER_CMD");
        let value = serde_json::to_value(&error).expect("error serializes");
        assert_eq!(value["code"], "E_NO_PROVIDER");
        assert_eq!(value["message"], "没有配置适配器");
        assert_eq!(value["data"]["detail"], "AUTOTEST_ADAPTER_CMD");
    }

    #[test]
    fn omits_data_when_there_is_none() {
        let value = serde_json::to_value(HostError::internal("boom")).expect("error serializes");
        assert!(value.get("data").is_none());
    }
}
