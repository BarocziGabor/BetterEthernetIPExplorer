"""Protocol constants, placeholder identity and the 16-byte command/status layouts."""
from typing import Final

ENIP_PORT: Final = 44818
IO_PORT: Final = 2222

CMD_NOP: Final = 0x0000
CMD_LIST_SERVICES: Final = 0x0004
CMD_LIST_IDENTITY: Final = 0x0063
CMD_REGISTER: Final = 0x0065
CMD_UNREGISTER: Final = 0x0066
CMD_SEND_RR: Final = 0x006F

SVC_GET_ALL: Final = 0x01
SVC_GET_ATTR: Final = 0x0E
SVC_SET_ATTR: Final = 0x10
SVC_FWD_OPEN: Final = 0x54
SVC_FWD_CLOSE: Final = 0x4E
SVC_UNCONN_SEND: Final = 0x52

# CIP general status codes
ST_OK: Final = 0x00
ST_CONN_FAIL: Final = 0x01
ST_PATH_ERR: Final = 0x04
ST_PATH_DEST: Final = 0x05
ST_BAD_SVC: Final = 0x08
ST_NOT_SETTABLE: Final = 0x0E
ST_NOT_ENOUGH: Final = 0x13
ST_ATTR_UNSUPPORTED: Final = 0x14
ST_TOO_MUCH: Final = 0x15

# Forward_Open extended status codes (check against the CIP spec if a scanner
# reports something unexpected; the log line always states the reason in words)
EXT_DUPLICATE: Final = 0x0100
EXT_OWNERSHIP: Final = 0x0106
EXT_NOT_FOUND: Final = 0x0107
EXT_TRANSPORT: Final = 0x0103
EXT_SIZE: Final = 0x0109
EXT_APP_PATH: Final = 0x0117
EXT_VENDOR: Final = 0x0114
EXT_PRODUCT: Final = 0x0115
EXT_T2O_TYPE: Final = 0x0124

# placeholders, NOT FANUC's real identity values
VENDOR: Final = 9999
DEVTYPE: Final = 0x2B
PRODUCT: Final = 1
REV: Final[tuple[int, int]] = (1, 0)
PRODUCT_NAME: Final = b"MOCK FANUC R-30iA Mate"

SCALES: Final[tuple[int, ...]] = (10, 10, 10, 100, 100, 100)    # counts per mm / per deg
CMD_FMT: Final = "<H6hH"        # 16 bytes each
STATUS_FMT: Final = "<HH6h"
