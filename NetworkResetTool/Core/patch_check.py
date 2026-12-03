import re


TARGET_PATCH_VERSION = "V200R022SPH227"
TARGET_PATCH_NAME = "s5731-s_v200r022sph227.pat"


def check_patch(output):
    """Возвращает (успех, список причин ошибки)."""
    problems = []

    def field(pattern):
        match = re.search(
            pattern,
            output,
            re.MULTILINE | re.IGNORECASE,
        )
        return match.group(1).strip() if match else None

    package = field(
        r"^[ \t]*Patch Package Name[ \t]*:[ \t]*([^\r\n]+)"
    )
    version = field(
        r"^[ \t]*Patch Package Version[ \t]*:[ \t]*([^\r\n]+)"
    )
    file_state = field(
        r"^[ \t]*The state of the patch state file is:"
        r"[ \t]*([^\r\n]+)"
    )
    current_state = field(
        r"^[ \t]*The current state is:[ \t]*([^\r\n]+)"
    )

    if package:
        filename = package.replace("\\", "/").rsplit("/", 1)[-1]

        if filename.casefold() != TARGET_PATCH_NAME.casefold():
            problems.append(
                f"Используется другой файл патча: {filename}"
            )
    else:
        problems.append("Не получено имя пакета патча")

    if not version or version.upper() != TARGET_PATCH_VERSION:
        problems.append(
            f"Версия патча: {version or 'не определена'}; "
            f"ожидалась {TARGET_PATCH_VERSION}"
        )

    if not file_state or file_state.casefold() != "running":
        problems.append(
            "Состояние файла патча: "
            f"{file_state or 'не определено'}"
        )

    if not current_state or current_state.casefold() != "running":
        problems.append(
            "Текущее состояние патча: "
            f"{current_state or 'не определено'}"
        )

    if not re.search(
        r"^[ \t]*No hot patch error occurs on any board\.[ \t]*\r?$",
        output,
        re.MULTILINE | re.IGNORECASE,
    ):
        problems.append(
            "Не получено подтверждение отсутствия ошибок hot patch"
        )

    # Строки таблиц:
    # Slot  Type         State    Count  [Time]
    # 0     C            Running  58     ...
    # 0     ENP          Running  1
    # 0     REMOTE_UNIT  Running  1
    rows = re.findall(
        r"^[ \t]*(\d+)[ \t]+"
        r"([A-Za-z][A-Za-z0-9_-]*)[ \t]+"
        r"([A-Za-z][A-Za-z0-9_-]*)[ \t]+"
        r"(\d+)(?:[ \t]+[^\r\n]*)?[ \t]*\r?$",
        output,
        re.MULTILINE,
    )

    if not rows:
        problems.append("Не получены строки состояния компонентов")

    for slot, component, state, count in rows:
        if state.casefold() != "running":
            problems.append(
                f"Слот {slot}, компонент {component}: {state}"
            )

        if int(count) == 0:
            problems.append(
                f"Слот {slot}, компонент {component}: Count = 0"
            )

    # Не принимаем оборванный вывод за успешную проверку.
    if not re.search(
        r"(?:^|[\r\n])[ \t]*<[^<>\r\n]+>[ \t]*\Z",
        output.rstrip(),
    ):
        problems.append("Не получен конец ответа оборудования")

    return not problems, problems