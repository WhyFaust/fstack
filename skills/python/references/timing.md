# Время в Python-автотестах

## Сроки и задержки

Если проверке нужна граница срока или правило задержки, передай источник времени и функцию ожидания. Для абсолютного срока используй согласованную временную шкалу, например календарное время UTC из контракта. Для длительности бери монотонные часы. В тесте подставь часы, которые продвигаются вместе с ожиданием. В примере повтор разрешён строго до дедлайна, а задержка ограничена оставшимся временем.

```python
from time import monotonic, sleep

import pytest


def wait_for_retry(deadline, *, now=monotonic, pause=sleep):
    remaining = deadline - now()
    if remaining <= 0:
        return False
    pause(min(2, remaining))
    return now() < deadline


@pytest.mark.parametrize(
    ("deadline", "allowed", "delays"),
    [
        pytest.param(43, True, [2], id="before-deadline"),
        pytest.param(41, False, [1], id="reaches-deadline"),
        pytest.param(40, False, [], id="already-expired"),
    ],
)
def test_retry_deadline(deadline, allowed, delays):
    current = 40
    requested = []

    def advance(seconds):
        nonlocal current
        requested.append(seconds)
        current += seconds

    assert wait_for_retry(deadline, now=lambda: current, pause=advance) is allowed
    assert requested == delays
```

Проверь момент точно на границе, когда замена `<` на `<=` ошибочно разрешает повтор. Подставляемое время проверяет решение клиента. Если контракт зависит от часов сервиса, планировщика или реального сетевого таймаута, проверь эту границу отдельно через соответствующий интерфейс с допуском, заданным контрактом.
