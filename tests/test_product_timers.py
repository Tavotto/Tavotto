"""`support/product_timers`：conftest 靠它认出产品起的延时回调。认不出 = 看护空转。"""

import threading

from support import product_timers
from tavotto.engine import deprepair


def test_the_undo_retention_timer_is_found_and_cancelled(tmp_path):
    before = product_timers.live()
    own = threading.Timer(600, lambda: None)  # 测试自己起的：不归它管
    own.daemon = True
    own.start()
    try:
        deprepair._schedule_undo_expiry(str(tmp_path))
        mine = product_timers.live() - before
        assert len(mine) == 1 and own not in mine
        assert product_timers.cancel(mine) == []
        assert not product_timers.live() - before
        assert own.is_alive() and not own.finished.is_set()
    finally:
        own.cancel()
