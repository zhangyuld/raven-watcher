#!/usr/bin/env python3
"""获取今天的农历日期（公历转农历）。纯标准库，内嵌 1900–2100 农历数据表。

入参：无。
出参：ok 为 true 时返回公历 date、农历年（数字+干支+生肖）、农历月日数值键
（lunar_month / lunar_day / lunar_leap）以及展示文本。农历月日数值键是给
主程序做「农历定时任务匹配」用的。
"""
from raven_runtime import cli, result_entry, workspace
import json
import sys
from datetime import date

# 农历数据表：下标 0 对 1900 年，共 201 项（1900–2100）。
# 编码含义：
#   bit3..bit0      = 闰月（0 表示无闰月）
#   bit16 (0x10000) = 闰月天数（1=30 天，0=29 天）
#   bit15..bit4     = 正月至十二月的天数（1=30 天，0=29 天）
LUNAR_INFO = [
    0x04bd8, 0x04ae0, 0x0a570, 0x054d5, 0x0d260, 0x0d950, 0x16554, 0x056a0, 0x09ad0, 0x055d2,
    0x04ae0, 0x0a5b6, 0x0a4d0, 0x0d250, 0x1d255, 0x0b540, 0x0d6a0, 0x0ada2, 0x095b0, 0x14977,
    0x04970, 0x0a4b0, 0x0b4b5, 0x06a50, 0x06d40, 0x1ab54, 0x02b60, 0x09570, 0x052f2, 0x04970,
    0x06566, 0x0d4a0, 0x0ea50, 0x06e95, 0x05ad0, 0x02b60, 0x186e3, 0x092e0, 0x1c8d7, 0x0c950,
    0x0d4a0, 0x1d8a6, 0x0b550, 0x056a0, 0x1a5b4, 0x025d0, 0x092d0, 0x0d2b2, 0x0a950, 0x0b557,
    0x06ca0, 0x0b550, 0x15355, 0x04da0, 0x0a5b0, 0x14573, 0x052b0, 0x0a9a8, 0x0e950, 0x06aa0,
    0x0aea6, 0x0ab50, 0x04b60, 0x0aae4, 0x0a570, 0x05260, 0x0f263, 0x0d950, 0x05b57, 0x056a0,
    0x096d0, 0x04dd5, 0x04ad0, 0x0a4d0, 0x0d4d4, 0x0d250, 0x0d558, 0x0b540, 0x0b6a0, 0x195a6,
    0x095b0, 0x049b0, 0x0a974, 0x0a4b0, 0x0b27a, 0x06a50, 0x06d40, 0x0af46, 0x0ab60, 0x09570,
    0x04af5, 0x04970, 0x064b0, 0x074a3, 0x0ea50, 0x06b58, 0x055c0, 0x0ab60, 0x096d5, 0x092e0,
    0x0c960, 0x0d954, 0x0d4a0, 0x0da50, 0x07552, 0x056a0, 0x0abb7, 0x025d0, 0x092d0, 0x0cab5,
    0x0a950, 0x0b4a0, 0x0baa4, 0x0ad50, 0x055d9, 0x04ba0, 0x0a5b0, 0x15176, 0x052b0, 0x0a930,
    0x07954, 0x06aa0, 0x0ad50, 0x05b52, 0x04b60, 0x0a6e6, 0x0a4e0, 0x0d260, 0x0ea65, 0x0d530,
    0x05aa0, 0x076a3, 0x096d0, 0x04afb, 0x04ad0, 0x0a4d0, 0x1d0b6, 0x0d250, 0x0d520, 0x0dd45,
    0x0b5a0, 0x056d0, 0x055b2, 0x049b0, 0x0a577, 0x0a4b0, 0x0aa50, 0x1b255, 0x06d20, 0x0ada0,
    0x14b63, 0x09370, 0x049f8, 0x04970, 0x064b0, 0x168a6, 0x0ea50, 0x06b20, 0x1a6c4, 0x0aae0,
    0x092e0, 0x0d2e3, 0x0c960, 0x0d557, 0x0d4a0, 0x0da50, 0x05d55, 0x056a0, 0x0a6d0, 0x055d4,
    0x052d0, 0x0a9b8, 0x0a950, 0x0b4a0, 0x0b6a6, 0x0ad50, 0x055a0, 0x0aba4, 0x0a5b0, 0x052b0,
    0x0b273, 0x06930, 0x07337, 0x06aa0, 0x0ad50, 0x14b55, 0x04b60, 0x0a570, 0x054e4, 0x0d160,
    0x0e968, 0x0d520, 0x0daa0, 0x16aa6, 0x056d0, 0x04ae0, 0x0a9d4, 0x0a2d0, 0x0d150, 0x0f252,
    0x0d520,
]
# 农历 1900 年正月初一 == 公历 1900-01-31（offset 基准日）
BASE = date(1900, 1, 31)

GAN = ["甲", "乙", "丙", "丁", "戊", "己", "庚", "辛", "壬", "癸"]
ZHI = ["子", "丑", "寅", "卯", "辰", "巳", "午", "未", "申", "酉", "戌", "亥"]
SHENGXIAO = ["鼠", "牛", "虎", "兔", "龙", "蛇", "马", "羊", "猴", "鸡", "狗", "猪"]
MONTH_CN = ["正", "二", "三", "四", "五", "六", "七", "八", "九", "十", "冬", "腊"]
DAY_CN = [
    "初一", "初二", "初三", "初四", "初五", "初六", "初七", "初八", "初九", "初十",
    "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十",
    "廿一", "廿二", "廿三", "廿四", "廿五", "廿六", "廿七", "廿八", "廿九", "三十",
]


def fail(message):
    print(json.dumps({"ok": False, "error": message}, ensure_ascii=False))
    sys.stderr.write(message + "\n")
    raise SystemExit(1)


def l_year_days(year):
    """农历某年总天数。12 个月最少 348 天，加上 12 个月里 30 天的月份，外加闰月天数。"""
    total = 348
    i = 0x8000
    while i > 0x8:  # bit15..bit4 共十二个月
        if LUNAR_INFO[year - 1900] & i:
            total += 1
        i >>= 1
    return total + leap_days(year)


def leap_month(year):
    return LUNAR_INFO[year - 1900] & 0xF


def leap_days(year):
    if leap_month(year):
        return 30 if LUNAR_INFO[year - 1900] & 0x10000 else 29
    return 0


def month_days(year, m):
    if LUNAR_INFO[year - 1900] & (0x10000 >> m):
        return 30
    return 29


def solar_to_lunar(solar):
    """把公历日期转成 (year, month, day, is_leap)。算法支取著名农历换算表。"""
    offset = (solar - BASE).days
    if offset < 0:
        fail("日期早于 1900，超出农历换算范围")

    # 先定位农历年（offset 表示公历日距 1900 正月初一的天数）
    year = 0
    for y in range(1900, 2101):
        days = l_year_days(y)
        if offset < days:
            year = y
            break
        offset -= days
    if year == 0:
        fail("日期晚于 2100，超出农历换算范围")

    leap = leap_month(year)
    is_leap = False
    m = 1
    temp = 0
    while m <= 12 and offset > 0:
        if leap > 0 and m == leap + 1 and not is_leap:
            m -= 1          # 先进入闰月
            is_leap = True
            temp = leap_days(year)
        else:
            temp = month_days(year, m)
        if is_leap and m == leap + 1:
            is_leap = False
        offset -= temp
        m += 1
    # offset / m 在结束时的修正
    if offset == 0 and leap > 0 and m == leap + 1:
        if is_leap:
            is_leap = False
        else:
            is_leap = True
            m -= 1
    if offset < 0:
        offset += temp
        m -= 1

    return year, m, offset + 1, is_leap


@result_entry
def main(params: dict) -> dict:
    """Execute the reviewed tool with Raven JSON parameters."""
    try:
        arg = params  # 本工具无必填参数，仅校验入参是合法 JSON
    except json.JSONDecodeError:
        fail("参数不是合法 JSON")

    target = arg.get("date") if isinstance(arg, dict) else None
    if target:
        try:
            year, mon, day = (int(x) for x in target.split("-"))
            today = date(year, mon, day)
        except (TypeError, ValueError):
            fail("date 须为 YYYY-MM-DD 格式")
    else:
        today = date.today()
    try:
        y, m, d, is_leap = solar_to_lunar(today)
    except SystemExit:
        raise
    month_text = MONTH_CN[m - 1]
    if is_leap:
        month_text = "闰" + month_text
    ganzhi = GAN[(y - 4) % 10] + ZHI[(y - 4) % 12]

    print(json.dumps({
        "ok": True,
        "date": today.isoformat(),
        "lunar_year": y,
        "lunar_ganzhi": ganzhi,
        "lunar_shengxiao": SHENGXIAO[(y - 4) % 12],
        "lunar_month": m,
        "lunar_day": d,
        "lunar_leap": is_leap,
        "month_text": month_text,
        "day_text": DAY_CN[d - 1],
        "text": "%s年%s月%s%s" % (ganzhi, month_text, DAY_CN[d - 1], "（闰）" if is_leap else ""),
    }, ensure_ascii=False))


if __name__ == "__main__":
    cli(main)