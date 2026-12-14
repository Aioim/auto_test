//! Read the project's pytest configuration without executing project code.
//!
//! Precedence mirrors pytest: `pytest.ini` → `pyproject.toml`
//! (`[tool.pytest.ini_options]`) → `tox.ini` → `setup.cfg` (`[tool:pytest]`).
//! Parsing is textual and bounded; nothing here imports project code.

use std::path::{Path, PathBuf};

const MAX_BYTES: usize = 256_000;

#[derive(Debug, Clone)]
pub struct PytestConfig {
    pub path: PathBuf,
    pub addopts: String,
    pub junitxml: Option<String>,
}

pub fn read_pytest_config(root: &Path) -> Option<PytestConfig> {
    let candidates: [(PathBuf, Option<&str>); 4] = [
        (root.join("pytest.ini"), Some("pytest")),
        (root.join("pyproject.toml"), None),
        (root.join("tox.ini"), Some("tool:pytest")),
        (root.join("setup.cfg"), Some("tool:pytest")),
    ];
    for (path, section) in candidates {
        if !path.is_file() {
            continue;
        }
        let text = read_text(&path)?;
        let addopts = match section {
            Some(section) => ini_addopts(&text, section),
            None => toml_addopts(&text),
        };
        let Some(addopts) = addopts else {
            continue;
        };
        let addopts = addopts.trim().to_string();
        return Some(PytestConfig {
            path,
            junitxml: junitxml_value(&addopts),
            addopts,
        });
    }
    None
}

fn read_text(path: &Path) -> Option<String> {
    let bytes = std::fs::read(path).ok()?;
    let text = String::from_utf8_lossy(&bytes[..bytes.len().min(MAX_BYTES)]).into_owned();
    Some(text)
}

fn ini_addopts(text: &str, section: &str) -> Option<String> {
    let mut current: Option<String> = None;
    let mut addopts: Option<String> = None;
    let mut collecting = false;
    for raw in text.lines() {
        let line = raw.trim_end();
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') || trimmed.starts_with(';') {
            continue;
        }
        if trimmed.starts_with('[') && trimmed.ends_with(']') {
            current = Some(trimmed[1..trimmed.len() - 1].trim().to_string());
            collecting = false;
            continue;
        }
        if current.as_deref() != Some(section) {
            continue;
        }
        if raw.chars().next().map(char::is_whitespace).unwrap_or(false) && collecting {
            if let Some(value) = addopts.as_mut() {
                if !value.is_empty() {
                    value.push(' ');
                }
                value.push_str(trimmed);
            }
            continue;
        }
        let split = trimmed
            .find('=')
            .or_else(|| trimmed.find(':'))
            .filter(|index| *index > 0);
        let Some(index) = split else {
            collecting = false;
            continue;
        };
        let key = trimmed[..index].trim().to_ascii_lowercase();
        if key != "addopts" {
            collecting = false;
            continue;
        }
        let mut value = trimmed[index + 1..].trim().to_string();
        if value.len() >= 2 {
            let first = value.chars().next().unwrap_or(' ');
            let last = value.chars().last().unwrap_or(' ');
            if (first == '"' && last == '"') || (first == '\'' && last == '\'') {
                value = value[1..value.len() - 1].to_string();
            }
        }
        addopts = Some(value);
        collecting = true;
    }
    addopts
}

fn toml_addopts(text: &str) -> Option<String> {
    let mut in_section = false;
    let mut collecting: Option<String> = None;
    let mut array: Option<String> = None;
    for raw in text.lines() {
        let trimmed = raw.trim();
        if trimmed.starts_with('[') && trimmed.ends_with(']') && !trimmed.contains('=') {
            in_section = trimmed == "[tool.pytest.ini_options]";
            continue;
        }
        if !in_section {
            continue;
        }
        if let Some(buffer) = array.as_mut() {
            buffer.push_str(trimmed);
            if trimmed.contains(']') {
                let items = parse_toml_array(buffer);
                return Some(items.join(" "));
            }
            continue;
        }
        let Some(eq) = trimmed.find('=') else {
            continue;
        };
        if trimmed[..eq].trim() != "addopts" {
            continue;
        }
        let value = trimmed[eq + 1..].trim();
        if value.starts_with('[') {
            if value.contains(']') {
                return Some(parse_toml_array(value).join(" "));
            }
            array = Some(value.to_string());
        } else if value.starts_with('"') || value.starts_with('\'') {
            collecting = Some(unquote(value).to_string());
            return collecting;
        } else {
            return Some(value.trim().to_string());
        }
    }
    collecting
}

fn parse_toml_array(text: &str) -> Vec<String> {
    let mut values = Vec::new();
    let mut current = String::new();
    let mut quote: Option<char> = None;
    let mut escaped = false;
    for character in text.chars() {
        if let Some(active) = quote {
            if escaped {
                current.push(character);
                escaped = false;
            } else if character == '\\' && active == '"' {
                escaped = true;
            } else if character == active {
                values.push(current.clone());
                current.clear();
                quote = None;
            } else {
                current.push(character);
            }
        } else if character == '"' || character == '\'' {
            quote = Some(character);
        }
    }
    values
}

fn unquote(value: &str) -> &str {
    let value = value.trim();
    if value.len() >= 2 {
        let first = value.chars().next().unwrap_or(' ');
        let last = value.chars().last().unwrap_or(' ');
        if (first == '"' && last == '"') || (first == '\'' && last == '\'') {
            return &value[1..value.len() - 1];
        }
    }
    value
}

fn junitxml_value(addopts: &str) -> Option<String> {
    let index = addopts.find("--junitxml")?;
    let rest = addopts[index + "--junitxml".len()..].trim_start();
    let rest = rest.strip_prefix('=').unwrap_or(rest).trim_start();
    if rest.is_empty() {
        return None;
    }
    let value = if let Some(quote) = rest.chars().next().filter(|c| *c == '"' || *c == '\'') {
        let body = &rest[quote.len_utf8()..];
        let end = body.find(quote)?;
        &body[..end]
    } else {
        rest.split_whitespace().next().unwrap_or("")
    };
    let value = value.trim();
    (!value.is_empty()).then(|| value.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(label: &str) -> PathBuf {
        static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let path = std::env::temp_dir().join(format!(
            "autotest-pytest-config-{label}-{}-{}",
            std::process::id(),
            COUNTER.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
        ));
        std::fs::create_dir_all(&path).expect("temp dir");
        path
    }

    #[test]
    fn reads_pytest_ini_addopts_and_junitxml() {
        let base = temp_dir("ini");
        std::fs::write(
            base.join("pytest.ini"),
            "[pytest]\naddopts = -q --junitxml=old.xml -p no:cacheprovider\n",
        )
        .expect("ini");
        let config = read_pytest_config(&base).expect("config");
        assert_eq!(config.junitxml.as_deref(), Some("old.xml"));
        assert!(config.addopts.contains("-q"));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn reads_toml_array_addopts() {
        let base = temp_dir("toml");
        std::fs::write(
            base.join("pyproject.toml"),
            "[tool.pytest.ini_options]\naddopts = [\"-q\", \"--junitxml\", \"old.xml\"]\n",
        )
        .expect("toml");
        let config = read_pytest_config(&base).expect("config");
        assert_eq!(config.junitxml.as_deref(), Some("old.xml"));
        assert_eq!(config.addopts, "-q --junitxml old.xml");
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn respects_pytest_precedence() {
        let base = temp_dir("precedence");
        std::fs::write(base.join("pytest.ini"), "[pytest]\naddopts = -q\n").expect("ini");
        std::fs::write(base.join("setup.cfg"), "[tool:pytest]\naddopts = -x\n").expect("cfg");
        let config = read_pytest_config(&base).expect("config");
        assert_eq!(
            config.path.file_name().and_then(|name| name.to_str()),
            Some("pytest.ini")
        );
        assert_eq!(config.addopts, "-q");
        let _ = std::fs::remove_dir_all(&base);
    }
}
