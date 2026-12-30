# 颜色表

## 题目描述

colors.txt 的第二行写着哪个英文颜色名？从 1 开始计数。

附件为01-colors.txt。

## 解题思路

文件里每行写了一种颜色。第一行是 red，从 1 开始数，下一行就是要找的 blue。

## 解题步骤

### 复现方法

1. 读取 colors.txt，按换行符拆开。
   核对要点为 从上到下依次是 red、blue、green。

2. 按题目给出的行号取第二行。
   核对要点为 第二行是 blue。

### 1. 题目描述

![题目描述](screenshots/01_题目描述.png)

*题面和提交格式。*

### 2. 附件分析

读取附件长度和开头的内容。下面的 Python 代码从标准输入读取 01-colors.txt。

~~~python
import sys
data = sys.stdin.buffer.read()
print(f'{len(data)} bytes')
print(data[:160].decode('utf-8', errors='replace'))
~~~

实际输出如下。

~~~
15 bytes
red
blue
green
~~~

![附件分析](screenshots/02_附件分析.png)

*读取附件的原始内容。*

### 3. 关键发现

文件里每行写了一种颜色。第一行是 red，从 1 开始数，下一行就是要找的 blue。

![关键发现](screenshots/03_关键发现.png)

*记录本轮可以核对的线索。*

### 4. 获取 Flag

![获取 Flag](screenshots/04_获取Flag.png)

*按题目规定的格式整理候选答案。*

### 5. 解题结果

![解题结果](screenshots/05_解题结果.png)

*逐字核对后的验证记录。*

## Flag

~~~
blue
~~~

## 验证结果

本地复核通过，尚未确认平台判分。重新打开 colors.txt，从第一行开始计数，第二行与答案一致。
