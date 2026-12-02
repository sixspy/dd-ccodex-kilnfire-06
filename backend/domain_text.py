"""窑场文案与状态机说明（供页面/报表引用）。"""
from __future__ import annotations

STATE_LABELS = {
    "draft": "草稿",
    "ready": "待烧",
    "firing": "烧成中",
    "sealed": "曲线已封",
    "finished": "已出窑",
    "void": "作废",
}

KILN_STATUS_LABELS = {
    "idle": "空闲",
    "firing": "在烧",
    "cooling": "冷却",
    "maintenance": "检修",
}

HELP = {
    "seal": "曲线封存后正式测温点不可改；若需纠错只能走影子改点，再由服务端原子升正（题面甲乙择一）。",
    "inspect": "正式检选必须对齐封存戳；未封存窑次禁止落正式检选行。",
    "stubs": "外置测温仪空桩与窑内湿度空桩未接通时，禁止起烧，也禁止用历史缓存顶替实时读数。",
    "warehouse": "仅对齐封存的检选批次可入货位；容量超限整笔拒绝。",
    "glaze_bind": (
        "釉料批次未绑定窑车编组时禁止确认装窑。釉批二维码与装窑确认戳必须分窗核对；"
        "窑车装窑页的“已占用/可确认”提示不得代替绑定完成记录。"
    ),
    "load_confirm": (
        "甲路径：绑定校验与正式装窑行同一事务落库，未绑定或釉批号与装窑行窑次戳错位时正式装窑表零新行。"
    ),
    "load_lock": "占位键「釉料装窑互斥」；落败方只记装窑争用痕，正式装窑位禁写，争用痕不写进取舍册正文。",
}


def label_state(state: str) -> str:
    return STATE_LABELS.get(state, state)


def label_kiln_status(status: str) -> str:
    return KILN_STATUS_LABELS.get(status, status)


def help_text(key: str) -> str:
    return HELP.get(key, "")


PAGE_BLURBS = {
    "firing": "开立窑次、起烧与结束。起烧前空桩必须接通。",
    "curve": "测温点采集与封存。封存后正式点只读。",
    "inspect": "出窑检选。正式模式必须对齐封存戳。",
    "glaze": "釉料批号、扫入绑定与关闭。未扫入不得确认装窑。",
    "cart": "窑车主档与装窑占用。占用状态不等于绑定完成。",
    "loadConfirm": "装窑确认口。绑定校验与正式装窑行同事务，未绑定零新行。",
    "bindAudit": "釉料绑定册与正式装窑行分册对读。",
    "loadLock": "釉料装窑互斥锁与争用痕。落败方禁写正式装窑位。",
    "loading": "匣钵层位明细，供装窑密度核对。正式行须有绑定记录。",
    "warehouse": "检选入仓与货位容量。",
    "stubs": "测温仪/湿度空桩桥接状态。",
    "handbook": "窑场操作章节速查。",
    "audit": "关键写操作审计只读。",
}


def page_blurb(page_id: str) -> str:
    return PAGE_BLURBS.get(page_id, "")
