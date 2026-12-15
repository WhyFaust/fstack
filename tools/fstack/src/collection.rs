use crate::{package::require, Result};
use regex::Regex;
use serde_json::{json, Value};
use std::{
    fs::{self, File},
    io::Read,
    path::Path,
};

fn load(path: &Path) -> Result<String> {
    const LIMIT: u64 = 16 * 1024 * 1024;
    let metadata = fs::metadata(path).map_err(|error| error.to_string())?;
    require(metadata.is_file(), "Нужен файл вывода pytest")?;
    let mut text = String::with_capacity(metadata.len().min(LIMIT) as usize);
    File::open(path)
        .and_then(|file| file.take(LIMIT + 1).read_to_string(&mut text))
        .map_err(|error| format!("{}: {error}", path.display()))?;
    require(
        text.len() as u64 <= LIMIT,
        "Файл сбора pytest превышает 16 МиБ",
    )?;
    Ok(text)
}

fn nodes<'a>(input: &'a str, summary: &Regex) -> Result<Vec<&'a str>> {
    let mut lines = input
        .trim_start_matches('\u{feff}')
        .lines()
        .filter(|line| !line.trim().is_empty());
    let footer = lines.next_back().ok_or("Пустой вывод pytest")?;
    let count = summary
        .captures(footer)
        .ok_or("Нет итоговой строки успешного сбора pytest")?;
    let selected: usize = count[1].parse().map_err(|_| "Некорректное число тестов")?;
    if let (Some(total), Some(deselected)) = (count.get(2), count.get(3)) {
        let total: usize = total
            .as_str()
            .parse()
            .map_err(|_| "Некорректное число тестов")?;
        let deselected: usize = deselected
            .as_str()
            .parse()
            .map_err(|_| "Некорректное число тестов")?;
        require(
            total.checked_sub(deselected) == Some(selected),
            "Расходятся итоги сбора pytest",
        )?;
    } else {
        require(
            count.get(2).is_none() && count.get(3).is_none(),
            "Неполные итоги сбора pytest",
        )?;
    }
    let mut result = Vec::new();
    for line in lines {
        let valid = line.split_once("::").is_some_and(|(path, case)| {
            path.trim() == path && path.ends_with(".py") && path.len() > 3 && !case.is_empty()
        });
        require(
            valid,
            "Найдена строка, которая не является node ID Python-теста",
        )?;
        result.push(line);
    }
    result.sort_unstable();
    require(
        result.windows(2).all(|pair| pair[0] != pair[1]),
        "В выводе повторяется node ID",
    )?;
    require(
        result.len() == selected,
        "Число node ID не совпадает с итогом pytest",
    )?;
    Ok(result)
}

fn example(id: &str) -> String {
    let mut chars = id.chars();
    let mut result: String = chars.by_ref().take(240).collect();
    if chars.next().is_some() {
        result.push('…');
    }
    result
}

fn difference(left: &[&str], right: &[&str]) -> (usize, Vec<String>) {
    let mut other = right.iter().copied().peekable();
    let mut missing = left.iter().copied().filter(|id| {
        while other.next_if(|item| item < id).is_some() {}
        other.peek() != Some(id)
    });
    let examples: Vec<_> = missing.by_ref().take(10).map(example).collect();
    (examples.len() + missing.count(), examples)
}

fn comparison(before: &str, after: &str) -> Result<Value> {
    let summary = Regex::new(r"^([1-9][0-9]*)(?:/([1-9][0-9]*))? tests? collected(?: \(([1-9][0-9]*) deselected\))? in [0-9]+(?:\.[0-9]+)?s$").unwrap();
    let before = nodes(before, &summary).map_err(|error| format!("Первый файл: {error}"))?;
    let after = nodes(after, &summary).map_err(|error| format!("Второй файл: {error}"))?;
    let (removed, removed_examples) = difference(&before, &after);
    let (added, added_examples) = difference(&after, &before);
    Ok(json!({
        "same": removed == 0 && added == 0,
        "before": before.len(),
        "after": after.len(),
        "removed": removed,
        "added": added,
        "removed_examples": removed_examples,
        "added_examples": added_examples
    }))
}

pub fn run(before: &Path, after: &Path) -> Result<()> {
    let report = comparison(&load(before)?, &load(after)?)?;
    println!("{report}");
    require(
        report["same"] == true,
        "Состав собранных тестов различается",
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_identity_is_order_independent_but_keeps_parameter_variants() {
        let first = "qa.py::test_order[north]\nqa.py::test_order[south:: east]\n\n2 tests collected in 0.01s\n";
        let reordered = "\u{feff}qa.py::test_order[south:: east]\r\nqa.py::test_order[north]\r\n\r\n2 tests collected in 0.02s\r\n";
        assert_eq!(comparison(first, reordered).unwrap()["same"], true);

        let selected = "qa.py::test_order[north]\n\n1/2 test collected (1 deselected) in 0.01s\n";
        let difference = comparison(first, selected).unwrap();
        assert_eq!(difference["same"], false);
        assert_eq!(difference["removed"], 1);
        assert_eq!(
            difference["removed_examples"],
            json!(["qa.py::test_order[south:: east]"])
        );

        let changed = first.replace("north", "west");
        let equal_count = comparison(first, &changed).unwrap();
        assert_eq!(equal_count["same"], false);
        assert_eq!(equal_count["added"], 1);
        assert_eq!(equal_count["removed"], 1);
    }

    #[test]
    fn partial_empty_error_and_duplicate_outputs_never_pass() {
        for input in [
            "",
            "qa.py::test_a\n",
            "qa.py::test_a\n2 tests collected in 0.01s\n",
            "ERROR collecting qa.py\n1 test collected in 0.01s",
            "qa.py::test_a\nqa.py::test_a\n2 tests collected in 0.01s",
            "qa.py::test_a\n1/3 test collected (1 deselected) in 0.01s",
            "no tests collected in 0.01s",
        ] {
            assert!(comparison(input, input).is_err(), "{input}");
        }
    }
}
