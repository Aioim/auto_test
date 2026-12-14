//! Minimal shell-like command-line splitter.
//!
//! Whitespace separates, single/double quotes group, and a backslash escapes only
//! inside double quotes (Windows paths keep their backslashes). No shell is
//! involved: this only parses host-controlled values such as
//! `AUTOTEST_ADAPTER_CMD`.

pub fn split_command_line(raw: &str) -> Vec<String> {
    let mut args = Vec::new();
    let mut current = String::new();
    let mut quote: Option<char> = None;
    let mut escaped = false;

    for character in raw.chars() {
        if escaped {
            if character == '"' || character == '\\' {
                current.push(character);
            } else {
                current.push('\\');
                current.push(character);
            }
            escaped = false;
            continue;
        }
        match character {
            '\\' if quote == Some('"') => escaped = true,
            '"' | '\'' => {
                if quote == Some(character) {
                    quote = None;
                } else if quote.is_none() {
                    quote = Some(character);
                } else {
                    current.push(character);
                }
            }
            value if value.is_whitespace() && quote.is_none() => {
                if !current.is_empty() {
                    args.push(std::mem::take(&mut current));
                }
            }
            value => current.push(value),
        }
    }
    if !current.is_empty() {
        args.push(current);
    }
    args
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splits_quoted_arguments() {
        assert_eq!(
            split_command_line("python \"my adapter.py\" --flag"),
            vec!["python", "my adapter.py", "--flag"]
        );
        assert_eq!(
            split_command_line("C:\\Python\\python.exe -m autotest_core"),
            vec!["C:\\Python\\python.exe", "-m", "autotest_core"]
        );
        assert!(split_command_line("   ").is_empty());
    }
}
