"""Static CIP knowledge: class names, general status codes. Pure data, no I/O."""

CLASS_NAMES: dict[int, str] = {
    0x01: "Identity", 0x02: "MessageRouter", 0x03: "DeviceNet", 0x04: "Assembly", 0x05: "Connection",
    0x06: "ConnectionManager", 0x07: "Register", 0x08: "DiscreteInputPoint", 0x09: "DiscreteOutputPoint",
    0x0A: "AnalogInputPoint", 0x0B: "AnalogOutputPoint", 0x0E: "PresenceSensing", 0x0F: "Parameter",
    0x10: "ParameterGroup", 0x12: "Group", 0x1D: "DiscreteInputGroup", 0x1E: "DiscreteOutputGroup",
    0x1F: "DiscreteGroup", 0x20: "AnalogInputGroup", 0x21: "AnalogOutputGroup", 0x22: "AnalogGroup",
    0x23: "PositionSensor", 0x24: "PositionControllerSupervisor", 0x25: "PositionController",
    0x26: "BlockSequencer", 0x27: "CommandBlock", 0x28: "MotorData", 0x29: "ControlSupervisor",
    0x2A: "ACDrive", 0x2B: "AcknowledgeHandler", 0x2C: "Overload", 0x2D: "Softstart", 0x2E: "Selection",
    0x30: "SDeviceSupervisor", 0x31: "SAnalogSensor", 0x32: "SAnalogActuator", 0x37: "File",
    0x39: "SafetySupervisor", 0x3A: "SafetyValidator", 0x41: "EventLog", 0x42: "MotionAxis",
    0x43: "TimeSync", 0x44: "Modbus", 0x45: "OriginatorConnectionList", 0x46: "ModbusSerialLink",
    0xF0: "ControlNet", 0xF1: "ControlNetKeeper", 0xF2: "ControlNetScheduling", 0xF3: "ConnectionConfiguration",
    0xF4: "Port", 0xF5: "TCPIPInterface", 0xF6: "EtherNetLink", 0xF7: "CompoNetLink", 0xF8: "CompoNetRepeater",
}

# Class IDs probed when the device does not list its objects (Message Router attribute 1):
# standard (1-0x4F), vendor specific (0x64-0xC7), ControlNet/Ethernet specific (0xF0-0xFF).
DEFAULT_CLASS_PROBE = "1-0x4F,0x64-0xC7,0xF0-0xFF"

STATUS_NAMES: dict[int, str] = {
    0x00: "Success", 0x01: "Connection_failure", 0x02: "Resource_unavailable", 0x03: "Invalid_parameter_value",
    0x04: "Path_segment_error", 0x05: "Path_destination_unknown", 0x06: "Partial_transfer",
    0x07: "Connection_lost", 0x08: "Service_not_supported", 0x09: "Invalid_attribute_value",
    0x0A: "Attribute_list_error", 0x0B: "Already_in_requested_mode", 0x0C: "Object_state_conflict",
    0x0D: "Object_already_exists", 0x0E: "Attribute_not_settable", 0x0F: "Privilege_violation",
    0x10: "Device_state_conflict", 0x11: "Reply_data_too_large", 0x12: "Fragmentation_of_primitive_value",
    0x13: "Not_enough_data", 0x14: "Attribute_not_supported", 0x15: "Too_much_data",
    0x16: "Object_does_not_exist", 0x17: "Service_fragmentation_sequence_not_in_progress",
    0x18: "No_stored_attribute_data", 0x19: "Store_operation_failure", 0x1A: "Routing_failure_request_too_large",
    0x1B: "Routing_failure_response_too_large", 0x1C: "Missing_attribute_list_entry_data",
    0x1D: "Invalid_attribute_value_list", 0x1E: "Embedded_service_error", 0x1F: "Vendor_specific_error",
    0x20: "Invalid_parameter", 0x21: "Write_once_value_already_written", 0x22: "Invalid_reply_received",
    0x25: "Key_failure_in_path", 0x26: "Path_size_invalid", 0x27: "Unexpected_attribute_in_list",
    0x28: "Invalid_member_ID", 0x29: "Member_not_settable", 0x2A: "Group_2_only_server_general_failure",
}

# "The object/instance is not there" (a device answering anything else knows the object).
NOT_THERE_STATUSES = {0x05, 0x16}
# "This attribute is not readable here" while browsing attributes.
ABSENT_STATUSES = {0x05, 0x08, 0x14, 0x16}


def class_name(class_id: int) -> str:
    return CLASS_NAMES.get(class_id, f"Class_0x{class_id:X}")


def status_name(status: int) -> str:
    return STATUS_NAMES.get(status, f"Status_0x{status:02X}")
