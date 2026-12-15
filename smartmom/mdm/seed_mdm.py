"""主数据中心的标准预置（任何安装：启动时 / 演示数据流程里补齐，已有的编码不动）和演示数据（只在演示库、只补一次）。

标准代码：国家 / 地区 ISO 3166-1、币种 ISO 4217、时区 IANA、语言 ISO 639-1、中国省级行政区划 GB/T 2260 + 越南直辖市 ISO 3166-2:VN、
国民经济行业分类 GB/T 4754-2017 门类 + 制造业部分大类（含越南 VSIC 2018 对照）、证件类型（统一社会信用代码 / 身份证 / 越南税号 …）、
增值税率（中国 13 / 9 / 6 / 0，越南 10 / 8 / 5 / 0）、常用结算方式 / 付款条件、主要银行（SWIFT）、海关编码（HS 品目）、停机原因（六大损失）、文档类型。
"""
from ..i18n import _tr  # noqa: F401
from datetime import date, timedelta

from .. import db
from ..db import clock
from ..schema import TABLES

PUB = {'md_status': 'published', 'md_source': 'preset', 'md_version': 1}

TIMEZONES = [  # (IANA, 中文名, 英文名, 偏移, 夏令时)
    ('Asia/Shanghai', '中国标准时间（北京）', 'China Standard Time', '+08:00', False), ('Asia/Ho_Chi_Minh', '印度支那时间（胡志明市）', 'Indochina Time', '+07:00', False),
    ('Asia/Bangkok', '印度支那时间（曼谷）', 'Indochina Time (Bangkok)', '+07:00', False), ('Asia/Phnom_Penh', '印度支那时间（金边）', 'Indochina Time (Phnom Penh)', '+07:00', False),
    ('Asia/Vientiane', '印度支那时间（万象）', 'Indochina Time (Vientiane)', '+07:00', False), ('Asia/Jakarta', '西印尼时间（雅加达）', 'Western Indonesia Time', '+07:00', False),
    ('Asia/Yangon', '缅甸时间（仰光）', 'Myanmar Time', '+06:30', False), ('Asia/Kolkata', '印度标准时间', 'India Standard Time', '+05:30', False),
    ('Asia/Hong_Kong', '香港时间', 'Hong Kong Time', '+08:00', False), ('Asia/Macau', '澳门时间', 'Macao Time', '+08:00', False),
    ('Asia/Taipei', '台北时间', 'Taipei Time', '+08:00', False), ('Asia/Singapore', '新加坡时间', 'Singapore Time', '+08:00', False),
    ('Asia/Kuala_Lumpur', '马来西亚时间', 'Malaysia Time', '+08:00', False), ('Asia/Manila', '菲律宾时间', 'Philippine Time', '+08:00', False),
    ('Asia/Tokyo', '日本标准时间', 'Japan Standard Time', '+09:00', False), ('Asia/Seoul', '韩国标准时间', 'Korea Standard Time', '+09:00', False),
    ('Asia/Dubai', '海湾标准时间（迪拜）', 'Gulf Standard Time', '+04:00', False), ('Asia/Riyadh', '阿拉伯标准时间（利雅得）', 'Arabia Standard Time', '+03:00', False),
    ('Europe/Moscow', '莫斯科时间', 'Moscow Time', '+03:00', False), ('Europe/Istanbul', '土耳其时间', 'Turkey Time', '+03:00', False),
    ('Europe/London', '英国时间（伦敦）', 'UK Time (London)', '+00:00', True), ('Europe/Berlin', '中欧时间（柏林）', 'Central European Time (Berlin)', '+01:00', True),
    ('Europe/Paris', '中欧时间（巴黎）', 'Central European Time (Paris)', '+01:00', True), ('Europe/Rome', '中欧时间（罗马）', 'Central European Time (Rome)', '+01:00', True),
    ('Europe/Madrid', '中欧时间（马德里）', 'Central European Time (Madrid)', '+01:00', True), ('Europe/Amsterdam', '中欧时间（阿姆斯特丹）', 'Central European Time (Amsterdam)', '+01:00', True),
    ('Europe/Warsaw', '中欧时间（华沙）', 'Central European Time (Warsaw)', '+01:00', True), ('Europe/Prague', '中欧时间（布拉格）', 'Central European Time (Prague)', '+01:00', True),
    ('Europe/Budapest', '中欧时间（布达佩斯）', 'Central European Time (Budapest)', '+01:00', True), ('Africa/Johannesburg', '南非标准时间', 'South Africa Standard Time', '+02:00', False),
    ('America/New_York', '美国东部时间', 'US Eastern Time', '-05:00', True), ('America/Chicago', '美国中部时间', 'US Central Time', '-06:00', True),
    ('America/Denver', '美国山地时间', 'US Mountain Time', '-07:00', True), ('America/Los_Angeles', '美国太平洋时间', 'US Pacific Time', '-08:00', True),
    ('America/Toronto', '加拿大东部时间', 'Canada Eastern Time', '-05:00', True), ('America/Mexico_City', '墨西哥城时间', 'Mexico City Time', '-06:00', False),
    ('America/Sao_Paulo', '巴西利亚时间', 'Brasilia Time', '-03:00', False), ('Australia/Sydney', '澳大利亚东部时间', 'Australian Eastern Time', '+10:00', True),
    ('UTC', '协调世界时', 'Coordinated Universal Time', '+00:00', False),
]
LANGUAGES = [  # (语言环境代码, 名称, ISO 639-1, 英文名, URL 代码, 方向, 默认)
    ('zh-CN', '简体中文', 'zh', 'Chinese (Simplified)', 'zh-cn', 'ltr', True), ('zh-TW', '繁體中文', 'zh', 'Chinese (Traditional)', 'zh-tw', 'ltr', False),
    ('en', 'English', 'en', 'English', 'en', 'ltr', False), ('vi', 'Tiếng Việt', 'vi', 'Vietnamese', 'vi', 'ltr', False),
    ('ja', '日本語', 'ja', 'Japanese', 'ja', 'ltr', False), ('ko', '한국어', 'ko', 'Korean', 'ko', 'ltr', False), ('th', 'ภาษาไทย', 'th', 'Thai', 'th', 'ltr', False),
    ('de', 'Deutsch', 'de', 'German', 'de', 'ltr', False), ('fr', 'Français', 'fr', 'French', 'fr', 'ltr', False), ('es', 'Español', 'es', 'Spanish', 'es', 'ltr', False),
    ('ar', 'العربية', 'ar', 'Arabic', 'ar', 'rtl', False),
]
CURRENCIES = [  # (ISO 4217, 中文名, 英文名, 符号, 小数位, 数字代码)
    ('CNY', '人民币', 'Yuan Renminbi', '¥', 2, '156'), ('USD', '美元', 'US Dollar', '$', 2, '840'), ('EUR', '欧元', 'Euro', '€', 2, '978'),
    ('JPY', '日元', 'Yen', '¥', 0, '392'), ('VND', '越南盾', 'Dong', '₫', 0, '704'), ('KRW', '韩元', 'Won', '₩', 0, '410'), ('GBP', '英镑', 'Pound Sterling', '£', 2, '826'),
    ('HKD', '港元', 'Hong Kong Dollar', 'HK$', 2, '344'), ('MOP', '澳门元', 'Pataca', 'MOP$', 2, '446'), ('TWD', '新台币', 'New Taiwan Dollar', 'NT$', 2, '901'),
    ('THB', '泰铢', 'Baht', '฿', 2, '764'), ('MYR', '林吉特', 'Malaysian Ringgit', 'RM', 2, '458'), ('SGD', '新加坡元', 'Singapore Dollar', 'S$', 2, '702'),
    ('IDR', '印尼盾', 'Rupiah', 'Rp', 2, '360'), ('PHP', '菲律宾比索', 'Philippine Peso', '₱', 2, '608'), ('INR', '印度卢比', 'Indian Rupee', '₹', 2, '356'),
    ('AUD', '澳大利亚元', 'Australian Dollar', 'A$', 2, '036'), ('CAD', '加拿大元', 'Canadian Dollar', 'C$', 2, '124'), ('MXN', '墨西哥比索', 'Mexican Peso', 'Mex$', 2, '484'),
    ('BRL', '巴西雷亚尔', 'Brazilian Real', 'R$', 2, '986'), ('RUB', '俄罗斯卢布', 'Russian Ruble', '₽', 2, '643'), ('TRY', '土耳其里拉', 'Turkish Lira', '₺', 2, '949'),
    ('AED', '阿联酋迪拉姆', 'UAE Dirham', 'AED', 2, '784'), ('SAR', '沙特里亚尔', 'Saudi Riyal', 'SAR', 2, '682'), ('KHR', '柬埔寨瑞尔', 'Riel', 'KHR', 2, '116'),
    ('LAK', '老挝基普', 'Lao Kip', 'LAK', 2, '418'), ('MMK', '缅甸元', 'Kyat', 'MMK', 2, '104'), ('PLN', '波兰兹罗提', 'Zloty', 'zł', 2, '985'),
    ('CZK', '捷克克朗', 'Czech Koruna', 'Kč', 2, '203'), ('HUF', '匈牙利福林', 'Forint', 'Ft', 2, '348'), ('ZAR', '南非兰特', 'Rand', 'R', 2, '710'),
]
ID_TYPES = [  # (编码, 名称, 英文名, 国家, 主体, 长度, 正则, 校验方式, 全局唯一, 判重键)
    ('CN-USCC', '统一社会信用代码', 'Unified Social Credit Code', 'CN', 'org', '18', r'^[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}$', 'uscc', True, True),
    ('CN-ID', '居民身份证', 'Resident Identity Card', 'CN', 'person', '18', r'^\d{17}[\dXx]$', 'cn_id', True, True),
    ('VN-MST', '越南税号（MST）', 'Vietnam Tax Code (MST)', 'VN', 'org', '10,13', r'^\d{10}(-?\d{3})?$', 'vn_mst', True, True),
    ('VN-CCCD', '越南公民身份证（CCCD）', 'Vietnam Citizen ID (CCCD)', 'VN', 'person', '12', r'^\d{12}$', 'regex', True, True),
    ('US-EIN', '美国雇主识别号（EIN）', 'Employer Identification Number', 'US', 'org', '9,10', r'^\d{2}-?\d{7}$', 'regex', True, True),
    ('JP-CN', '日本法人番号', 'Japan Corporate Number', 'JP', 'org', '13', r'^\d{13}$', 'regex', True, True),
    ('EU-VAT', '欧盟增值税号', 'EU VAT Number', None, 'org', '', r'^[A-Z]{2}[0-9A-Z]{2,13}$', 'regex', True, True),
    ('DUNS', '邓白氏编码', 'D-U-N-S Number', None, 'org', '9', r'^\d{9}$', 'regex', True, False),
    ('PASSPORT', '护照', 'Passport', None, 'person', '', r'^[A-Z0-9]{5,20}$', 'regex', False, False),
]
COUNTRIES = [  # (alpha-2, 中文名, 英文名, alpha-3, 数字, 时区, 区号, 币种, 语言, 证件类型)
    ('CN', '中国', 'China', 'CHN', '156', 'Asia/Shanghai', '+86', 'CNY', 'zh-CN', 'CN-USCC'), ('VN', '越南', 'Viet Nam', 'VNM', '704', 'Asia/Ho_Chi_Minh', '+84', 'VND', 'vi', 'VN-MST'),
    ('US', '美国', 'United States of America', 'USA', '840', 'America/New_York', '+1', 'USD', 'en', 'US-EIN'), ('JP', '日本', 'Japan', 'JPN', '392', 'Asia/Tokyo', '+81', 'JPY', 'ja', 'JP-CN'),
    ('KR', '韩国', 'Korea, Republic of', 'KOR', '410', 'Asia/Seoul', '+82', 'KRW', 'ko', None), ('DE', '德国', 'Germany', 'DEU', '276', 'Europe/Berlin', '+49', 'EUR', 'de', 'EU-VAT'),
    ('FR', '法国', 'France', 'FRA', '250', 'Europe/Paris', '+33', 'EUR', 'fr', 'EU-VAT'), ('IT', '意大利', 'Italy', 'ITA', '380', 'Europe/Rome', '+39', 'EUR', None, 'EU-VAT'),
    ('ES', '西班牙', 'Spain', 'ESP', '724', 'Europe/Madrid', '+34', 'EUR', 'es', 'EU-VAT'), ('NL', '荷兰', 'Netherlands', 'NLD', '528', 'Europe/Amsterdam', '+31', 'EUR', None, 'EU-VAT'),
    ('PL', '波兰', 'Poland', 'POL', '616', 'Europe/Warsaw', '+48', 'PLN', None, 'EU-VAT'), ('CZ', '捷克', 'Czechia', 'CZE', '203', 'Europe/Prague', '+420', 'CZK', None, 'EU-VAT'),
    ('HU', '匈牙利', 'Hungary', 'HUN', '348', 'Europe/Budapest', '+36', 'HUF', None, 'EU-VAT'),
    ('GB', '英国', 'United Kingdom of Great Britain and Northern Ireland', 'GBR', '826', 'Europe/London', '+44', 'GBP', 'en', None),
    ('TH', '泰国', 'Thailand', 'THA', '764', 'Asia/Bangkok', '+66', 'THB', 'th', None), ('MY', '马来西亚', 'Malaysia', 'MYS', '458', 'Asia/Kuala_Lumpur', '+60', 'MYR', None, None),
    ('SG', '新加坡', 'Singapore', 'SGP', '702', 'Asia/Singapore', '+65', 'SGD', 'en', None), ('ID', '印度尼西亚', 'Indonesia', 'IDN', '360', 'Asia/Jakarta', '+62', 'IDR', None, None),
    ('PH', '菲律宾', 'Philippines', 'PHL', '608', 'Asia/Manila', '+63', 'PHP', 'en', None), ('IN', '印度', 'India', 'IND', '356', 'Asia/Kolkata', '+91', 'INR', 'en', None),
    ('KH', '柬埔寨', 'Cambodia', 'KHM', '116', 'Asia/Phnom_Penh', '+855', 'KHR', None, None), ('LA', '老挝', "Lao People's Democratic Republic", 'LAO', '418', 'Asia/Vientiane', '+856', 'LAK', None, None),
    ('MM', '缅甸', 'Myanmar', 'MMR', '104', 'Asia/Yangon', '+95', 'MMK', None, None), ('HK', '中国香港', 'Hong Kong, China', 'HKG', '344', 'Asia/Hong_Kong', '+852', 'HKD', 'zh-TW', None),
    ('MO', '中国澳门', 'Macao, China', 'MAC', '446', 'Asia/Macau', '+853', 'MOP', 'zh-TW', None), ('TW', '中国台湾', 'Taiwan, China', 'TWN', '158', 'Asia/Taipei', '+886', 'TWD', 'zh-TW', None),
    ('AU', '澳大利亚', 'Australia', 'AUS', '036', 'Australia/Sydney', '+61', 'AUD', 'en', None), ('CA', '加拿大', 'Canada', 'CAN', '124', 'America/Toronto', '+1', 'CAD', 'en', None),
    ('MX', '墨西哥', 'Mexico', 'MEX', '484', 'America/Mexico_City', '+52', 'MXN', 'es', None), ('BR', '巴西', 'Brazil', 'BRA', '076', 'America/Sao_Paulo', '+55', 'BRL', None, None),
    ('RU', '俄罗斯', 'Russian Federation', 'RUS', '643', 'Europe/Moscow', '+7', 'RUB', None, None), ('TR', '土耳其', 'Türkiye', 'TUR', '792', 'Europe/Istanbul', '+90', 'TRY', None, None),
    ('AE', '阿联酋', 'United Arab Emirates', 'ARE', '784', 'Asia/Dubai', '+971', 'AED', 'ar', None), ('SA', '沙特阿拉伯', 'Saudi Arabia', 'SAU', '682', 'Asia/Riyadh', '+966', 'SAR', 'ar', None),
    ('ZA', '南非', 'South Africa', 'ZAF', '710', 'Africa/Johannesburg', '+27', 'ZAR', 'en', None),
]
CN_PROVINCES = [  # GB/T 2260 省级（编码, 名称, 英文, 简拼）
    ('110000', '北京市', 'Beijing', 'BJ'), ('120000', '天津市', 'Tianjin', 'TJ'), ('130000', '河北省', 'Hebei', 'HE'), ('140000', '山西省', 'Shanxi', 'SX'),
    ('150000', '内蒙古自治区', 'Inner Mongolia', 'NM'), ('210000', '辽宁省', 'Liaoning', 'LN'), ('220000', '吉林省', 'Jilin', 'JL'), ('230000', '黑龙江省', 'Heilongjiang', 'HL'),
    ('310000', '上海市', 'Shanghai', 'SH'), ('320000', '江苏省', 'Jiangsu', 'JS'), ('330000', '浙江省', 'Zhejiang', 'ZJ'), ('340000', '安徽省', 'Anhui', 'AH'),
    ('350000', '福建省', 'Fujian', 'FJ'), ('360000', '江西省', 'Jiangxi', 'JX'), ('370000', '山东省', 'Shandong', 'SD'), ('410000', '河南省', 'Henan', 'HA'),
    ('420000', '湖北省', 'Hubei', 'HB'), ('430000', '湖南省', 'Hunan', 'HN'), ('440000', '广东省', 'Guangdong', 'GD'), ('450000', '广西壮族自治区', 'Guangxi', 'GX'),
    ('460000', '海南省', 'Hainan', 'HI'), ('500000', '重庆市', 'Chongqing', 'CQ'), ('510000', '四川省', 'Sichuan', 'SC'), ('520000', '贵州省', 'Guizhou', 'GZ'),
    ('530000', '云南省', 'Yunnan', 'YN'), ('540000', '西藏自治区', 'Xizang', 'XZ'), ('610000', '陕西省', 'Shaanxi', 'SN'), ('620000', '甘肃省', 'Gansu', 'GS'),
    ('630000', '青海省', 'Qinghai', 'QH'), ('640000', '宁夏回族自治区', 'Ningxia', 'NX'), ('650000', '新疆维吾尔自治区', 'Xinjiang', 'XJ'), ('710000', '台湾省', 'Taiwan', 'TW'),
    ('810000', '香港特别行政区', 'Hong Kong SAR', 'HK'), ('820000', '澳门特别行政区', 'Macao SAR', 'MO'),
]
CN_CITIES = [('410100', '郑州市', 'Zhengzhou', 'ZZ', '410000'), ('410300', '洛阳市', 'Luoyang', 'LY', '410000'), ('410700', '新乡市', 'Xinxiang', 'XX', '410000'),
             ('440100', '广州市', 'Guangzhou', 'GZ', '440000'), ('440300', '深圳市', 'Shenzhen', 'SZ', '440000'), ('320500', '苏州市', 'Suzhou', 'SZ', '320000')]
VN_CITIES = [('VN-HN', 'Hà Nội', 'Hanoi', 'HN'), ('VN-SG', 'Thành phố Hồ Chí Minh', 'Ho Chi Minh City', 'HCM'), ('VN-HP', 'Hải Phòng', 'Hai Phong', 'HP'),
             ('VN-DN', 'Đà Nẵng', 'Da Nang', 'DN'), ('VN-CT', 'Cần Thơ', 'Can Tho', 'CT')]
INDUSTRY = [  # GB/T 4754-2017 门类 / 大类（编码, 名称, 英文, 上级, VSIC 2018）
    ('A', '农、林、牧、渔业', 'Agriculture, forestry, animal husbandry and fishery', None, 'A'), ('B', '采矿业', 'Mining', None, 'B'),
    ('C', '制造业', 'Manufacturing', None, 'C'), ('D', '电力、热力、燃气及水生产和供应业', 'Electricity, heat, gas and water supply', None, 'D'),
    ('E', '建筑业', 'Construction', None, 'F'), ('F', '批发和零售业', 'Wholesale and retail trade', None, 'G'), ('G', '交通运输、仓储和邮政业', 'Transport, storage and postal services', None, 'H'),
    ('H', '住宿和餐饮业', 'Accommodation and catering', None, 'I'), ('I', '信息传输、软件和信息技术服务业', 'Information transmission, software and IT services', None, 'J'),
    ('J', '金融业', 'Finance', None, 'K'), ('K', '房地产业', 'Real estate', None, 'L'), ('L', '租赁和商务服务业', 'Leasing and business services', None, 'N'),
    ('M', '科学研究和技术服务业', 'Scientific research and technical services', None, 'M'), ('N', '水利、环境和公共设施管理业', 'Water conservancy, environment and public facilities', None, 'E'),
    ('O', '居民服务、修理和其他服务业', 'Resident services, repair and other services', None, 'S'), ('P', '教育', 'Education', None, 'P'),
    ('Q', '卫生和社会工作', 'Health and social work', None, 'Q'), ('R', '文化、体育和娱乐业', 'Culture, sports and entertainment', None, 'R'),
    ('S', '公共管理、社会保障和社会组织', 'Public administration, social security and social organizations', None, 'O'), ('T', '国际组织', 'International organizations', None, 'U'),
    ('C30', '非金属矿物制品业', 'Non-metallic mineral products', 'C', 'C23'), ('C31', '黑色金属冶炼和压延加工业', 'Smelting and pressing of ferrous metals', 'C', 'C24'),
    ('C32', '有色金属冶炼和压延加工业', 'Smelting and pressing of non-ferrous metals', 'C', 'C24'), ('C33', '金属制品业', 'Fabricated metal products', 'C', 'C25'),
    ('C34', '通用设备制造业', 'General-purpose machinery', 'C', 'C28'), ('C35', '专用设备制造业', 'Special-purpose machinery', 'C', 'C28'),
    ('C36', '汽车制造业', 'Motor vehicles', 'C', 'C29'), ('C38', '电气机械和器材制造业', 'Electrical machinery and equipment', 'C', 'C27'),
    ('C39', '计算机、通信和其他电子设备制造业', 'Computers, communication and other electronic equipment', 'C', 'C26'),
]
TAX_RATES = [('CN-VAT13', '增值税 13%', 'VAT 13%', 13, 'CN'), ('CN-VAT9', '增值税 9%', 'VAT 9%', 9, 'CN'), ('CN-VAT6', '增值税 6%', 'VAT 6%', 6, 'CN'),
             ('CN-VAT0', '增值税零税率', 'VAT zero rate', 0, 'CN'), ('VN-VAT10', '越南增值税 10%', 'Vietnam VAT 10%', 10, 'VN'),
             ('VN-VAT8', '越南增值税 8%（减征）', 'Vietnam VAT 8% (reduced)', 8, 'VN'), ('VN-VAT5', '越南增值税 5%', 'Vietnam VAT 5%', 5, 'VN'),
             ('VN-VAT0', '越南增值税 0%（出口）', 'Vietnam VAT 0% (export)', 0, 'VN')]
SETTLE = [('TT', '电汇', 'transfer', 0, 'net', '国内 / 跨境转账'), ('BA', '银行承兑汇票', 'bill', 180, 'net', '国内大额货款'), ('CA', '商业承兑汇票', 'bill', 90, 'net', '战略客户'),
          ('LC', '信用证', 'credit', 60, 'net', '进出口'), ('CASH', '现金', 'cash', 0, 'cash', '零星采购'), ('PRE', '预付款', 'transfer', 0, 'prepay', '新客户 / 定制件'),
          ('OFFSET', '往来冲抵', 'offset', 0, 'net', '客商互抵')]
PAY_TERMS = [  # (编码, 名称, 英文, 天数, 起算, 折扣天数 1, 折扣 1, 分期, 结算)
    ('NET30', '月结 30 天', 'Net 30', 30, 'invoice', None, None, '', 'TT'), ('NET60', '月结 60 天', 'Net 60', 60, 'invoice', None, None, '', 'TT'),
    ('NET90', '月结 90 天', 'Net 90', 90, 'invoice', None, None, '', 'BA'), ('EOM30', '月末起算 30 天', 'EOM 30', 30, 'eom', None, None, '', 'TT'),
    ('2-10-N30', '10 天内付 2% 折扣，30 天到期', '2/10 Net 30', 30, 'invoice', 10, 2.0, '', 'TT'), ('PREPAY', '预付', 'Prepayment', 0, 'doc', None, None, '', 'PRE'),
    ('COD', '货到付款', 'Cash on delivery', 0, 'receipt', None, None, '', 'TT'), ('INST-3070', '30% 预付 + 70% 60 天', '30% advance, 70% in 60 days', 60, 'doc', None, None,
                                                                                   '30@0,70@60', 'TT'),
]
BANKS = [  # (编码, 名称, 英文, 国家, 银行代码, SWIFT)
    ('ICBC', '中国工商银行', 'Industrial and Commercial Bank of China', 'CN', '102', 'ICBKCNBJ'), ('ABC', '中国农业银行', 'Agricultural Bank of China', 'CN', '103', 'ABOCCNBJ'),
    ('BOC', '中国银行', 'Bank of China', 'CN', '104', 'BKCHCNBJ'), ('CCB', '中国建设银行', 'China Construction Bank', 'CN', '105', 'PCBCCNBJ'),
    ('BOCOM', '交通银行', 'Bank of Communications', 'CN', '301', 'COMMCNSH'), ('CMB', '招商银行', 'China Merchants Bank', 'CN', '308', 'CMBCCNBS'),
    ('VCB', 'Vietcombank', 'Joint Stock Commercial Bank for Foreign Trade of Vietnam', 'VN', 'VCB', 'BFTVVNVX'),
    ('BIDV', 'BIDV', 'Joint Stock Commercial Bank for Investment and Development of Vietnam', 'VN', 'BIDV', 'BIDVVNVX'),
    ('VTB', 'VietinBank', 'Vietnam Joint Stock Commercial Bank for Industry and Trade', 'VN', 'CTG', 'ICBVVNVX'),
    ('AGRI', 'Agribank', 'Vietnam Bank for Agriculture and Rural Development', 'VN', 'AGRI', 'VBAAVNVX'),
    ('TCB', 'Techcombank', 'Vietnam Technological and Commercial Joint Stock Bank', 'VN', 'TCB', 'VTCBVNVX'),
]
HS = [('7325', '其他铸造制品（钢铁）', 'Other cast articles of iron or steel', 'kg'), ('732510', '无可锻性铸铁制品', 'Cast articles of non-malleable cast iron', 'kg'),
      ('7601', '未锻轧铝', 'Unwrought aluminium', 'kg'), ('7616', '其他铝制品', 'Other articles of aluminium', 'kg'),
      ('8207', '手工具或机床用的可互换工具', 'Interchangeable tools for hand tools or machine tools', 'kg'), ('8481', '龙头、旋塞、阀门及类似装置', 'Taps, cocks, valves and similar appliances', 'kg'),
      ('8483', '传动轴、轴承座、齿轮及齿轮传动装置', 'Transmission shafts, bearing housings, gears and gearing', 'kg'),
      ('8708', '机动车辆的零件、附件', 'Parts and accessories of motor vehicles', 'kg'), ('870840', '变速箱及其零件', 'Gear boxes and parts thereof', 'kg'),
      ('9031', '其他测量或检验仪器、器具及机器', 'Measuring or checking instruments, appliances and machines n.e.s.', 'kg')]
DOWNTIME = [  # (编码, 名称, 英文, 上级, OEE, 损失, 典型 min, 关键词, 示例, 对策部门)
    ('DT-01', '设备故障', 'Equipment breakdown', None, 'avail', 'breakdown', 60, '故障,坏了,报警', '主轴报警停机', '设备部'),
    ('DT-0101', '机械故障', 'Mechanical failure', 'DT-01', 'avail', 'breakdown', 90, '机械,卡死,异响,断裂,磨损', '导轨卡死', '设备部'),
    ('DT-0102', '电气故障', 'Electrical failure', 'DT-01', 'avail', 'breakdown', 60, '电气,跳闸,伺服,驱动器,短路', '伺服驱动器报警', '设备部'),
    ('DT-0103', '液压 / 气动故障', 'Hydraulic / pneumatic failure', 'DT-01', 'avail', 'breakdown', 45, '液压,气压,漏油,漏气,气缸', '液压站压力低', '设备部'),
    ('DT-02', '换型调整', 'Changeover and setup', None, 'avail', 'setup', 40, '换型,换模,调机,首件', '换产品调机', '工艺部'),
    ('DT-0201', '换模', 'Die / mould change', 'DT-02', 'avail', 'setup', 45, '换模,上模,下模', '压铸机换模', '工艺部'),
    ('DT-0202', '首件调整', 'First-article adjustment', 'DT-02', 'avail', 'setup', 20, '首件,首检,调整', '首件尺寸调整', '质量部'),
    ('DT-03', '待料', 'Waiting for material', None, 'avail', 'material', 30, '待料,缺料,等料,没料', '毛坯未到', '计划部'),
    ('DT-04', '待人', 'Waiting for operator', None, 'avail', 'people', 20, '待人,缺人,没人,换班', '操作工未到岗', '生产部'),
    ('DT-05', '计划停机', 'Planned stop', None, 'none', 'plan', 120, '计划,保养,放假,停产,会议', '周保养', '生产部'),
    ('DT-0501', '计划保养', 'Planned maintenance', 'DT-05', 'none', 'plan', 120, '保养,点检,润滑', '月度保养', '设备部'),
    ('DT-0502', '停产 / 放假', 'Shutdown / holiday', 'DT-05', 'none', 'plan', 480, '放假,停产,停电', '节假日停产', '生产部'),
    ('DT-06', '短暂停机', 'Minor stop', None, 'perf', 'minor', 5, '卡料,堵料,掉件,短停', '送料卡料', '生产部'),
    ('DT-07', '速度损失', 'Reduced speed', None, 'perf', 'speed', 0, '降速,慢,节拍', '刀具磨损降速', '工艺部'),
    ('DT-08', '质量损失', 'Quality loss', None, 'quality', 'quality', 0, '废品,不良,返工,报废', '气孔报废', '质量部'),
]
DOC_TYPES = [  # (编码, 名称, 英文, 分类, 受控, 密级, 需审批, 保留年, 受控文件类型)
    ('WI', '作业指导书', 'Work instruction', 'controlled', True, 'internal', True, 5, 'wi'), ('DRW', '图纸', 'Drawing', 'drawing', True, 'secret', True, 10, 'drawing'),
    ('CP', '控制计划', 'Control plan', 'controlled', True, 'internal', True, 10, 'control_plan'), ('FMEA', 'PFMEA', 'PFMEA', 'controlled', True, 'internal', True, 10, 'pfmea'),
    ('NC', 'NC 程序', 'NC program', 'controlled', True, 'secret', True, 5, 'nc'), ('REC', '质量记录', 'Quality record', 'record', False, 'internal', False, 3, None),
    ('EXT', '外来文件', 'External document', 'external', True, 'internal', False, 5, 'other'), ('ATT', '附件', 'Attachment', 'attachment', False, 'internal', False, 1, None),
]


def _ensure(c, entity, key, row):
    r = db.get(c, entity, **{key: row[key]})
    if r:
        return r['id'], False
    return db.insert(c, entity, row, raw=True), True


def presets(c) -> dict:
    """标准预置（已有的编码不覆盖）。返回每类新增的条数。"""
    from . import settings
    made = {'mdm_setting': settings.ensure_presets(c)}

    def many(entity, rows, key='code'):
        n = 0
        ids = {}
        for row in rows:
            rid, new = _ensure(c, entity, key, row)
            ids[row[key]] = rid
            n += new
        made[entity] = n
        return ids
    tz = many('time_zone', [{'code': a, 'name': b, 'en_name': e, 'utc_offset': o, 'dst': d, **PUB} for a, b, e, o, d in TIMEZONES])
    lang = many('language', [{'code': a, 'name': b, 'iso': i, 'en_name': e, 'url_code': u, 'direction': d, 'is_default': df, 'ui': a in ('zh-CN', 'zh-TW', 'en', 'vi'), **PUB}
                             for a, b, i, e, u, d, df in LANGUAGES])
    cur = many('currency', [{'code': a, 'name': b, 'en_name': e, 'symbol': s, 'decimals': d, 'num': n, 'role': 'local' if a == 'CNY' else 'trade',
                             'quote': 'direct', 'report_unit': '', **PUB} for a, b, e, s, d, n in CURRENCIES])
    co = many('country', [{'code': a, 'name': b, 'en_name': e, 'iso3': i3, 'iso_num': num, 'timezone': tz.get(t), 'phone_code': ph, 'currency': cur.get(cu),
                           'language': lang.get(lg), **PUB} for a, b, e, i3, num, t, ph, cu, lg, _ in COUNTRIES])
    idt = many('id_type', [{'code': a, 'name': b, 'en_name': e, 'country': co.get(cc), 'subject': s, 'length': ln, 'regex': rx, 'method': m, 'unique': u, 'dedup_key': dk, **PUB}
                           for a, b, e, cc, s, ln, rx, m, u, dk in ID_TYPES])
    for a, *_, it in COUNTRIES:
        if it and co.get(a):
            r = db.get(c, 'country', co[a])
            if not r.get('id_type'):
                db.update(c, 'country', co[a], {'id_type': idt.get(it)}, raw=True)
    prov = many('admin_region', [{'code': a, 'name': b, 'en_name': e, 'abbr': ab, 'level': '1', 'country': co.get('CN'), 'standard': 'GB/T 2260', **PUB}
                                 for a, b, e, ab in CN_PROVINCES])
    n0 = made['admin_region']
    many('admin_region', [{'code': a, 'name': b, 'en_name': e, 'abbr': ab, 'level': '2', 'country': co.get('CN'), 'parent': prov.get(p), 'standard': 'GB/T 2260', **PUB}
                          for a, b, e, ab, p in CN_CITIES])
    n1 = made['admin_region']
    many('admin_region', [{'code': a, 'name': b, 'en_name': e, 'abbr': ab, 'level': '1', 'country': co.get('VN'), 'standard': 'ISO 3166-2:VN', **PUB} for a, b, e, ab in VN_CITIES])
    made['admin_region'] += n0 + n1
    ind = {}
    for code, name, en, parent, vsic in INDUSTRY:
        rid, new = _ensure(c, 'industry', 'code', {'code': code, 'name': name, 'en_name': en, 'parent': ind.get(parent), 'vsic': vsic, 'standard': 'GB/T 4754-2017',
                                                    'level': 2 if parent else 1, 'is_leaf': True, 'sort': len(ind) + 1, **PUB})
        ind[code] = rid
        made['industry'] = made.get('industry', 0) + new
        if parent and ind.get(parent):
            db.update(c, 'industry', ind[parent], {'is_leaf': False}, raw=True)
    many('tax_rate', [{'code': a, 'name': b, 'en_name': e, 'rate': r, 'tax': 'vat', 'scope': 'both', 'country': co.get(cc), **PUB} for a, b, e, r, cc in TAX_RATES])
    st = many('settle_method', [{'code': a, 'name': b, 'stype': t, 'days': d, 'pay_type': pt, 'scene': sc, 'status': 'active'} for a, b, t, d, pt, sc in SETTLE])
    many('pay_term', [{'code': a, 'name': b, 'en_name': e, 'days': d, 'base': base, 'disc_days1': dd, 'disc_pct1': dp, 'installments': ins, 'settle': st.get(s),
                       'pay_method': 'tt', 'cash_disc': f'{dp:g}/{dd} net {d}' if dd else '', **PUB} for a, b, e, d, base, dd, dp, ins, s in PAY_TERMS])
    many('bank', [{'code': a, 'name': b, 'en_name': e, 'country': co.get(cc), 'bank_code': bc, 'swift': sw, 'itype': 'bank', **PUB} for a, b, e, cc, bc, sw in BANKS])
    many('hs_code', [{'code': a, 'name': b, 'en_name': e, 'legal_unit': u, **PUB} for a, b, e, u in HS])
    dts = {}
    for code, name, en, parent, oee, loss, mins, kw, ex, dept in DOWNTIME:
        rid, new = _ensure(c, 'downtime_reason', 'code', {'code': code, 'name': name, 'en_name': en, 'parent': dts.get(parent), 'level': 2 if parent else 1, 'oee': oee,
                                                           'loss': loss, 'typical_min': mins, 'keywords': kw, 'example': ex, 'dept': dept, **PUB})
        dts[code] = rid
        made['downtime_reason'] = made.get('downtime_reason', 0) + new
    many('doc_type', [{'code': a, 'name': b, 'en_name': e, 'dclass': dc, 'controlled': ct, 'secrecy': s, 'need_approval': na, 'retention_years': y, 'ctrl_dtype': cd, **PUB}
                      for a, b, e, dc, ct, s, na, y, cd in DOC_TYPES])
    _events(c, made)
    return made


def _events(c, made):
    """事件目录：主数据分发事件（发布 / 变更 / 冻结），载荷结构按实体字段生成。"""
    from .refdata import gen_schema
    n = 0
    for ent in ('material', 'customer', 'supplier', 'org_unit', 'employee'):
        for ev, lab in (('publish', '发布'), ('change', '变更'), ('freeze', '冻结')):
            code = f'mdm.{ent}.{ev}'
            if db.get(c, 'open_event_type', code=code):
                continue
            from ..schema import BY_NAME
            db.insert(c, 'open_event_type', {'code': code, 'name': f'{BY_NAME[ent].label}{lab}', 'source': 'MDM', 'module': '主数据中心', 'version': 'v1', 'status': 'active',
                                             'entity': ent, 'schema': gen_schema(ent), 'semantics': 'at_least_once', 'retention_days': 90,
                                             'sample': {'event': code, 'entity': ent, 'id': 1, 'version': 1, 'data': {}}, **PUB}, raw=True)
            n += 1
    made['open_event_type'] = n


def run():
    """seed.run() 末尾调用：标准预置；演示库第一次再写演示数据。"""
    with db.engine.begin() as c:
        presets(c)
    with db.engine.begin() as c:
        if db.setting(c, 'demo_seed') != '1' or db.setting(c, 'mdm_demo') == '1':
            return
        from . import seed_mdm_demo
        seed_mdm_demo.run(c)
        db.set_setting(c, 'mdm_demo', '1', '主数据中心演示数据已写入')
    from . import seed_mdm_demo
    seed_mdm_demo.after()
