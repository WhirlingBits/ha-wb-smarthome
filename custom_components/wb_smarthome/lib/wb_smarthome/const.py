"""Constants of the WB Smarthome local API (protocol version 1)."""

API_VERSION = 1
DEFAULT_PORT = 80

MDNS_SERVICE_TYPE = "_wb-smarthome._tcp.local."

RPC_PATH = "/rpc"
INFO_PATH = "/info"

# Methods
METHOD_GET_INFO = "Device.GetInfo"
METHOD_GET_ENTITIES = "Device.GetEntities"
METHOD_GET_STATES = "Device.GetStates"
METHOD_GET_STATE = "Entity.GetState"
METHOD_COMMAND = "Entity.Command"

# Notifications
NOTIFY_STATE = "NotifyState"
NOTIFY_EVENT = "NotifyEvent"
NOTIFY_DEVICE = "NotifyDevice"

# Error codes
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_NOT_READY = -32000
ERR_NOT_FOUND = -32001
ERR_INVALID_VALUE = -32002
ERR_TOO_LARGE = -32003

MAX_COMMAND_LEN = 1024
