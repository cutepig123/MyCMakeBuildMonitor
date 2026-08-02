import time

# 1601-01-01 到 1970-01-01 的时间间隔（单位：100纳秒）
EPOCH_AS_FILETIME = 116444736000000000

def get_filetime_now() -> int:
    """获取当前的 Windows FILETIME 64位无符号整数"""
    # time.time_ns() 返回 Unix 纪元起经过的纳秒数
    # 除以 100 转换为 100 纳秒单位，再加上 1601 年的基准偏移量
    return (time.time_ns() // 100) + EPOCH_AS_FILETIME

# 测试输出
file_time_now = get_filetime_now()
print(file_time_now)

import ctypes
from ctypes import wintypes

# 定义 Windows FILETIME 结构体
class FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", wintypes.DWORD),
        ("dwHighDateTime", wintypes.DWORD)
    ]

def get_filetime_now_win32() -> int:
    """直接调用 Win32 API 获取 FILETIME"""
    ft = FILETIME()
    # GetSystemTimeAsFileTime 相当于 GetSystemTime + SystemTimeToFileTime
    ctypes.windll.kernel32.GetSystemTimeAsFileTime(ctypes.byref(ft))
    
    # 将高 32 位和低 32 位拼接到一个 64 位整数中
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

# 测试输出
file_time_now = get_filetime_now_win32()
print(file_time_now)
