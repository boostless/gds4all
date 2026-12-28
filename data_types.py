import re
from dataclasses import dataclass, field
from enum import Enum
from xml.etree.ElementTree import Element
from frames import BCM_MODULE, BCM_TESTER, ISO9141_HEADER, Framing, Request, parse_request, response_header_size
from utils import _get, get_message, get_lookup_table, get_from_collection

class ConversionType(Enum):
	SIMPLE = 1 # A * Y + B, Y unsigned
	SIGNED = 2 # A * Y + B, Y signed
	BITFIELD_ENUM = 3 # B bits wide field selected by a mask, looked up in a LUT
	MODULO = 5 # (A * Y + B) % C
	OFFSET_DIVIDE = 10 # (A + Y) / B
	INVERSE = 11 # A / Y + B
	RAW = 0 # anything we can't convert, shown as hex

class Protocol(Enum):
	J1850_VPW = 0x01
	J1850_PWM = 0x02
	ISO_9141  = 0x03
	ISO_14230 = 0x04
	CAN       = 0x05
	ISO_15765 = 0x06
	SCI_A_TRANS = 0x08
	SCI_B_ENGINE = 0x09
	SCI_B_TRANS = 0x0A
	ISO_9141_2 = 0x10001
	BOSCH_BCM = 0x100015

@dataclass
class GdsDataClass:
	@classmethod
	def from_xml (cls, element: Element, *args):
		return cls._from_xml(element, *args)

@dataclass
class Conversion(GdsDataClass):
	type: ConversionType
	factor: float = 1
	add: float = 0

	def _equation_factor (self) -> str:
		if self.factor != 1:
			return '{:g}*'.format(self.factor)
		else:
			return ''

	def _equation_add (self) -> str:
		if self.add != 0:
			if self.add < 0:
				return '+{:g}'.format(abs(self.add))
			else:
				return '-{:g}'.format(self.add)
		else:
			return ''

	# tunerpro format
	def to_equation (self) -> str:
		return '{}X{}'.format(self._equation_factor(), self._equation_add())

	def __repr__ (self) -> str:
		return self.to_equation()

	def apply (self, data: bytes) -> float | None:
		"""Physical value of the bytes, None if the conversion isn't known"""
		return None

@dataclass
class ConversionLinear(Conversion):
	signed: bool = False

	def __repr__ (self) -> str: # apparently __repr__ isnt inherited
		return self.to_equation()

	def apply (self, data: bytes) -> float | None:
		return self.factor * int.from_bytes(data, 'big', signed=self.signed) - self.add

@dataclass
class ConversionFormula(Conversion):
	a: float = 0
	b: float = 0
	c: float = 0

	def __repr__ (self) -> str:
		return {
			ConversionType.MODULO: '({0:g}*X+{1:g})%{2:g}',
			ConversionType.OFFSET_DIVIDE: '({0:g}+X)/{1:g}',
			ConversionType.INVERSE: '{0:g}/X+{1:g}',
		}.get(self.type, 'raw').format(self.a, self.b, self.c)

	def apply (self, data: bytes) -> float | None:
		x = int.from_bytes(data, 'big')
		try:
			if self.type == ConversionType.MODULO:
				return (self.a * x + self.b) % self.c
			if self.type == ConversionType.OFFSET_DIVIDE:
				return (self.a + x) / self.b
			if self.type == ConversionType.INVERSE:
				return self.a / x + self.b
		except ZeroDivisionError:
			pass
		return None

@dataclass
class ConversionBitfieldEnum(Conversion):
	type: ConversionType = ConversionType.BITFIELD_ENUM
	bitmask: int = 0
	width: int = 1
	values: list[str] = field(default_factory=list)

	@property
	def one_hot (self) -> bool:
		# nine values for one byte: none of the bits, or the one that is set (OBD fuel system status etc.)
		return self.width == 9

	@property
	def shift (self) -> int:
		return (self.bitmask & -self.bitmask).bit_length() - 1 if self.bitmask else 0

	def __repr__ (self) -> str:
		if self.one_hot:
			return 'bit set in X -> [{}]'.format('|'.join(self.values))
		return '((X&{}) >> {}) -> [{}]'.format(hex(self.bitmask), self.shift, '|'.join(self.values))

	def apply (self, data: bytes) -> int:
		x = int.from_bytes(data, 'big')
		if self.bitmask:
			x &= self.bitmask
		return x.bit_length() if self.one_hot else x >> self.shift

	def label (self, index: int) -> str:
		return self.values[index] if index < len(self.values) else str(index)

@dataclass
class Reading:
	"""A decoded value. `value` is what can be plotted, None if there is nothing to plot"""
	text: str
	value: float | None
	raw: bytes

@dataclass
class CurrentDataNode(GdsDataClass):
	index: str
	name: str

	request_payload: str
	response_prefix: str
	response_start_position: int # this should be added to self.position if operating on raw response frames
	position: int

	size: int
	data_type: str # byte order, 1 - msb, 2 - lsb first (keyvalue.xml)

	min_value: int | None
	max_value: int | None

	unit: str
	decimal_points: int

	conversion: Conversion

	request: Request | None = None
	offset: int = 0 # where the value is in the response PDU

	def __repr__ (self) -> str:
		return 'CurrentDataNode(i={}, name=\'{}\', position={}, size={}, unit=\'{}\', conversion={})'.format(self.index, self.name, self.position, self.size, self.unit, self.conversion)

	@property
	def byte_order (self) -> str:
		return 'little' if self.data_type == '2' else 'big'

	def decode (self, pdu: bytes) -> Reading | None:
		"""None if the response is too short to hold this value"""
		raw = pdu[self.offset:self.offset + self.size]
		if self.offset < 0 or len(raw) != self.size:
			return None
		value = self.conversion.apply(raw[::-1] if self.byte_order == 'little' else raw)
		if value is None:
			return Reading('0x' + raw.hex().upper(), None, raw)
		if isinstance(self.conversion, ConversionBitfieldEnum):
			return Reading(self.conversion.label(value), value, raw)
		return Reading('{:.{}f}'.format(value, self.decimal_points), value, raw)

@dataclass
class RequestNode(GdsDataClass):
	request_payload: str
	response_prefix: str # XX - wildcard
	index: str | None = field(default=None, repr=False)
	request: Request | None = field(default=None, repr=False)
	header_size: int = field(default=0, repr=False) # bytes before the PDU in GDS' positions

	@classmethod
	def _from_xml (cls, node: Element, framing: Framing | None = Framing.CAN):
		request = parse_request(node.get('request'), framing)
		return cls(
			request_payload=node.get('request'),
			response_prefix=node.get('response'),
			index=node.get('index'),
			request=request,
			header_size=response_header_size(node.get('response'), request, framing),
		)

#: what tests are made of: sessions and output control. Not security access or writing data
ACTUATION_SERVICES = frozenset({0x08, 0x10, 0x20, 0x30, 0x31, 0x32, 0x3E, 0xA0, 0xBF})

@dataclass
class ActuationTestNode(GdsDataClass):
	# header: ??
	index: str
	name: str

	start_condition: str
	stop_condition: str
	request_condition: str
	time: str # described by GDS, e.g. "1S On 1S Off 5 Times"
	request_time: int
	repeat: bool # the start request has to be repeated to keep the output on

	start_requests: list[RequestNode] # sent in this order, e.g. open a session, then switch the output
	stop_requests: list[RequestNode]

	# compid: str ??

	def __repr__ (self) -> str:
		return('ActuationTestNode(i={}, name=\'{}\', start_condition=\'{}\', start_payload={})'.format(self.index, self.name, self.start_condition, ' '.join(x.request_payload for x in self.start_requests)))

	@property
	def runnable (self) -> bool:
		"""Whether it can be started and, as important, stopped again"""
		return all(
			x and all(n.request is not None and n.request.service in ACTUATION_SERVICES for n in x)
			for x in (self.start_requests, self.stop_requests)
		)

@dataclass
class Dtc(GdsDataClass):
	header: str
	index: str
	mask: str # should be hex?
	freeze_index: str | None
	status: int | None = None
	description: str | None = None
	raw_code: int | None = None # as the module sends it. Not always the encoding of the header

	@classmethod
	def _from_xml (cls, node: Element):
		freeze = node.find('freezeindex')
		return cls(
			index=node.get('index'),
			header=node.get('header'),
			mask=node.get('mask') or node.get('maskingvalue'),
			freeze_index=freeze.get('index') if freeze is not None else None,
			raw_code=_get(node, 'commcode', cast_to=int, cast_args=(16,)),
		)

@dataclass
class DtcReadout(GdsDataClass):
	"""How the module's DTCs are read and laid out in the response"""
	requests: list[RequestNode]
	start_position: int
	code_size: int
	status_size: int

@dataclass
class InfoNode(GdsDataClass):
	name: str
	node: RequestNode
	start_position: int
	size: int
	expression: str # key of GDS' expresstype

	@property
	def offset (self) -> int:
		return self.start_position - 1 - self.node.header_size

	def decode (self, pdu: bytes) -> str:
		data = pdu[max(self.offset, 0):][:self.size]
		text = get_message(self.expression, 'expresstype')
		if self.expression == '1':
			if not any(data) or all(x == 0xFF for x in data):
				return '(blank)'
			return data.decode('latin-1').strip('\x00\xff ') if all(32 <= x < 127 or x in (0, 255) for x in data) else data.hex(' ').upper()
		if self.expression == '3':
			return str(int.from_bytes(data, 'big'))
		if '%' in text:
			formatted = _format(text, data)
			if formatted is not None:
				return formatted
		return data.hex(' ').upper()

def _format (template: str, data: bytes) -> str | None:
	"""printf with one byte per argument, the way GDS formats part and version numbers"""
	values = iter(data)
	def replace (match) -> str:
		kind, value = match.group(2).lower(), next(values)
		if kind == 'c':
			return chr(value) if 32 <= value < 127 else '?'
		return '{:{}{}}'.format(value, match.group(1), {'x': 'X', 'd': 'd'}[kind])
	try:
		return re.sub(r'%(\d*)([cCxXdD])', replace, template)
	except (StopIteration, RuntimeError):
		return None

@dataclass
class SupportedFunction(GdsDataClass):
	index: int
	description: str | None = None

#: GDS VCI K-line channel -> OBD pin. GDS doesn't spell this out: the systems using each channel were
#: compared with the pin table of Hyundai's 16 pin DLC cable (Hi-Scan Pro operation guide) -
#: ECS 3, engine 7, ABS 8, ASC 9, A/C 11, airbag 12. Channels without such a match are left out,
#: and so is 0x0001: the table suggests pin 1, but Hi-Scan reaches the headlight levelling on it over pin 7
KLINE_CHANNEL_PINS = {0x0004: 3, 0x0010: 7, 0x0020: 8, 0x0040: 9, 0x0100: 11, 0x0200: 12}
#: the same for the L-line. It follows the K-line numbering, channel 12 is pin 15
LLINE_PIN_15 = 0x1000

#: what may be sent just to connect: sessions and reads. Some definitions also switch outputs or start
#: routines there, which looking at a module must not do
CONNECT_SERVICES = frozenset({0x01, 0x10, 0x1A, 0x21, 0x22, 0x3E, 0x81, 0xA1, 0xB1})
DISCONNECT_SERVICES = frozenset({0x20, 0x82})

@dataclass
class CommunicationSetup(GdsDataClass):
	tx_id: int | None # CAN: id we send on. K-line: address of the module
	rx_id: int | None # CAN: id the module answers on. K-line: address of the tester
	vss_channel: str # ???
	protocol: Protocol | None
	protocol_name: str

	supported_functions: list[SupportedFunction]
	start_requests: list[Request] = field(default_factory=list)
	stop_requests: list[Request] = field(default_factory=list)
	keepalive: Request | None = None
	kline_channel: int | None = None
	framing: Framing | None = None
	init_addresses: list[int] = field(default_factory=list) # ISO 9141-2 5-baud init
	ground_pin_15: bool = False # switches the K-line to the BCM

	@property
	def is_can (self) -> bool:
		return self.framing == Framing.CAN

	@property
	def is_kline (self) -> bool:
		return self.framing in (Framing.KWP, Framing.ISO9141, Framing.BCM)

	@property
	def unsupported_reason (self) -> str | None:
		"""Why we can't talk to this module, None if we can"""
		if self.framing is None:
			return 'Protocol {} is not implemented'.format(self.protocol_name)
		if self.framing == Framing.ISO9141 and not self.init_addresses:
			return 'The definition has no address for the 5-baud init'
		if self.tx_id is None or self.rx_id is None:
			return 'The definition has no usable module address'
		return None

	@property
	def description (self) -> str:
		"""The protocol in words"""
		return {
			Framing.CAN: 'KWP2000 over CAN (ISO 15765)', Framing.KWP: 'KWP2000 over K-line (ISO 14230)',
			Framing.ISO9141: 'ISO 9141-2 over K-line', Framing.BCM: 'Bosch BCM protocol over K-line',
		}.get(self.framing, self.protocol_name)

	@property
	def kline_pin (self) -> int | None:
		"""OBD pin of the module's K-line, None if it isn't on K-line or the pin isn't known"""
		return KLINE_CHANNEL_PINS.get(self.kline_channel) if self.is_kline else None

	def __repr__ (self) -> str:
		return 'CommunicationSetup(tx_id={}, rx_id={}, protocol={})'.format(hex(self.tx_id) if self.tx_id is not None else 'None', hex(self.rx_id) if self.rx_id is not None else 'None', self.protocol_name)

@dataclass
class Module(GdsDataClass):
	system_id: str
	communication_setup: CommunicationSetup | None = None
	current_data: list[CurrentDataNode] = field(default_factory=list)
	freeze_frame: list[CurrentDataNode] = field(default_factory=list) # GDS lists these among the current data
	dtcs: list[Dtc] = field(default_factory=list)
	dtc_readout: DtcReadout | None = None
	clear_requests: list[RequestNode] = field(default_factory=list)
	actuation_tests: list[ActuationTestNode] = field(default_factory=list)
	information: list[InfoNode] = field(default_factory=list)

	@staticmethod
	def _build_communication_setup (ecu: Element) -> CommunicationSetup | None:
		commset = ecu.find('commset')
		if commset is None:
			return None
		protocol_id = _get(commset, 'protocolid', '')
		try:
			protocol = Protocol(int(protocol_id, 16))
		except ValueError:
			protocol = None
		framing = _find_framing(protocol, ecu)

		def requests (path: str) -> list[Request]:
			parsed = [parse_request(x.get('request'), framing) for x in commset.findall(path)]
			return [x for x in parsed if x is not None]

		start_requests = requests('startcomm/requestnode')
		keepalive = requests('acknowledge')

		tx_id = rx_id = None
		if framing == Framing.CAN:
			# testerid and moduleid are unreliable, the frames themselves aren't
			nodes = [*commset.findall('startcomm/requestnode'), *commset.findall('acknowledge')]
			for node in nodes:
				request = parse_request(node.get('request'), framing)
				if request is None:
					continue
				tx_id = request.target
				try:
					rx_id = int((node.get('response') or '')[:4], 16)
				except ValueError:
					rx_id = tx_id + 8
				break
		elif framing == Framing.ISO9141:
			tx_id, rx_id = ISO9141_HEADER[1], ISO9141_HEADER[2]
		elif framing == Framing.BCM:
			tx_id, rx_id = BCM_TESTER, BCM_MODULE
		elif framing == Framing.KWP:
			known = [*start_requests, *keepalive]
			tx_id = known[0].target if known else _get(commset, 'moduleid', cast_to=int, cast_args=(16,))
			rx_id = known[0].source if known else _get(commset, 'testerid', cast_to=int, cast_args=(16,))

		hardware = commset.find('hardwareset')
		return CommunicationSetup(
			tx_id=tx_id,
			rx_id=rx_id,
			vss_channel=_get(commset, 'vsschannel'),
			protocol=protocol,
			protocol_name=protocol.name if protocol else (get_message(protocol_id, 'protocolid') or 'unknown')[:40],
			supported_functions=[
				SupportedFunction(index=_get(x, 'index')) for x in commset.findall('funcsupport/function')
			],
			start_requests=[x for x in start_requests if framing == Framing.BCM or x.service in CONNECT_SERVICES],
			framing=framing,
			init_addresses=[x for x in (_get(n, 'address', cast_to=int, cast_args=(16,)) for n in commset.findall('initaddress/initaddressvalue')) if x is not None],
			ground_pin_15=framing == Framing.BCM and hardware is not None and _get(hardware, 'l_linech', cast_to=int, cast_args=(16,)) == LLINE_PIN_15,
			stop_requests=[x for x in requests('commdown/requestnode') if framing == Framing.BCM or x.service in DISCONNECT_SERVICES],
			keepalive=keepalive[0] if keepalive else None,
			kline_channel=_get(hardware, 'k_linech', cast_to=int, cast_args=(16,)) if hardware is not None else None,
		)

	@staticmethod
	def _build_conversion (rule: Element) -> Conversion:
		def number (name: str) -> float:
			return _get(rule, name, 0.0, cast_to=float)

		try:
			kind = ConversionType(_get(rule, 'convtype', cast_to=int))
		except ValueError:
			return ConversionFormula(type=ConversionType.RAW)

		if kind in (ConversionType.SIMPLE, ConversionType.SIGNED):
			return ConversionLinear(
				type=kind,
				factor=_get(rule, 'A', 1.0, cast_to=float),
				add=-number('B'), # stored inverted, TunerPro equations subtract
				signed=kind == ConversionType.SIGNED,
			)
		if kind == ConversionType.BITFIELD_ENUM:
			return ConversionBitfieldEnum(
				bitmask=_get(rule, 'D', 0, cast_to=int, cast_args=(16,)),
				width=_get(rule, 'B', 1, cast_to=int),
				values=get_lookup_table(_get(rule, 'A')) or [],
			)
		return ConversionFormula(type=kind, a=number('A'), b=number('B'), c=number('C'))

	@classmethod
	def _build_current_data (cls, ecu: Element, framing: Framing | None) -> list[CurrentDataNode]:
		nodes = []
		for node in ecu.findall('currentdata/currentdatanode'):
			rule = node.find('convrule')
			position = _get(node, 'realpos', cast_to=int)
			start = _get(node, 'startpos', cast_to=int)
			size = _get(node, 'datasize', cast_to=int)
			if rule is None or position is None or start is None or not size:
				continue

			index = _get(node, 'index')
			request = parse_request(node.get('requestcode'), framing)
			nodes.append(CurrentDataNode(
				index=index,
				name=get_from_collection(index, 'currentdata') or 'Unnamed parameter {}'.format(index),
				request_payload=_get(node, 'requestcode'),
				response_prefix=_get(node, 'response'),
				response_start_position=start,
				position=position,
				size=size,
				data_type=_get(node, 'datatype'),
				min_value=_get(node, 'minvalue', cast_to=int, cast_args=(16,)),
				max_value=_get(node, 'maxvalue', cast_to=int, cast_args=(16,)),
				unit=_clean_unit(get_message(_get(node, 'unit'), attribute='unit')),
				# 1 - integer, 2 - one decimal, 3 - two, 7 - three
				decimal_points={'1': 0, '2': 1, '3': 2, '7': 3}.get(_get(node, 'floatrange'), 2),
				conversion=cls._build_conversion(rule),
				request=request,
				offset=start + position - 2 - response_header_size(node.get('response'), request, framing),
			))
		return nodes

	@staticmethod
	def _build_actuation_tests (ecu: Element, framing: Framing | None) -> list[ActuationTestNode]:
		tests = []
		for node in ecu.findall('actuationtest/actuationtestnode'):
			def requests (name: str) -> list[RequestNode]:
				return [RequestNode.from_xml(x, framing) for x in node.findall(name + '/requestnode') if x.get('request')]

			index = _get(node, 'index')
			tests.append(ActuationTestNode(
				index=index,
				name=get_from_collection(index, 'actuationtest') or 'Unnamed test {}'.format(index),
				start_condition=get_message(_get(node, 'actuationtestcondition'), 'actuationtestcondition'),
				stop_condition=get_message(_get(node, 'stopcondition'), 'stopcondition'),
				request_condition=get_message(_get(node, 'requestcondition'), 'requestcondition'),
				time=_duration(get_message(_get(node, 'actuationtesttime'), 'actuationtesttime')),
				request_time=_get(node, 'requesttime', cast_to=int),
				repeat=_get(node, 'requestcondition') == '1',
				start_requests=requests('starttest'),
				stop_requests=requests('stoptest') + requests('endtest'),
			))
		return tests

	@staticmethod
	def _build_information (ecu: Element, framing: Framing | None) -> list[InfoNode]:
		information = []
		for node in ecu.findall('ecuinfo/ecuinfonode'):
			element = node.find('requestnode')
			start, size = _get(node, 'startpos', cast_to=int), _get(node, 'readno', cast_to=int)
			if element is None or not start or not size:
				continue
			request = RequestNode.from_xml(element, framing)
			if request.request is None:
				continue
			information.append(InfoNode(
				name=get_message(_get(node, 'index'), 'index').strip(' :') or 'Information {}'.format(_get(node, 'index')),
				node=request,
				start_position=start,
				size=size,
				expression=_get(node, 'expresstype', '')[:5].strip(),
			))
		return information

	@staticmethod
	def _build_dtc_readout (ecu: Element, framing: Framing | None) -> DtcReadout | None:
		section = ecu.find('dtc')
		if section is None:
			return None
		requests = [RequestNode.from_xml(x, framing) for x in section.findall('requestcodetree/requestnode')]
		requests = [x for x in requests if x.request is not None]
		if not requests:
			return None
		return DtcReadout(
			requests=requests,
			start_position=_get(section, 'startpos', 0, cast_to=int),
			code_size=_get(section, 'readno', 2, cast_to=int),
			status_size=_get(section, 'skipno', 0, cast_to=int),
		)

	@classmethod
	def _from_xml (cls, ecu: Element) -> 'Module':
		setup = cls._build_communication_setup(ecu)
		framing = setup.framing if setup is not None else None
		values = cls._build_current_data(ecu, framing)
		clear = [RequestNode.from_xml(x, framing) for x in ecu.findall('erasememory/requestnode')]
		return cls(
			system_id=ecu.get('systemid'),
			dtcs=[Dtc.from_xml(x) for x in ecu.findall('dtc/dtcitemtree')],
			dtc_readout=cls._build_dtc_readout(ecu, framing),
			clear_requests=[x for x in clear if x.request is not None],
			communication_setup=setup,
			current_data=[x for x in values if not _is_frozen(x)],
			freeze_frame=[x for x in values if _is_frozen(x)],
			actuation_tests=cls._build_actuation_tests(ecu, framing),
			information=cls._build_information(ecu, framing),
		)

def _find_framing (protocol: Protocol | None, ecu: Element) -> Framing | None:
	"""None if we can't talk to it. Protocol ids alone don't tell the old K-line protocols apart"""
	if protocol in (Protocol.CAN, Protocol.ISO_15765):
		return Framing.CAN
	if protocol == Protocol.ISO_14230:
		return Framing.KWP
	requests = [x.get('requestcode') for x in ecu.findall('currentdata/currentdatanode')]
	requests += [x.get('request') for x in ecu.findall('dtc/requestcodetree/requestnode')]
	if protocol == Protocol.ISO_9141_2 and any(parse_request(x, Framing.ISO9141) for x in requests):
		return Framing.ISO9141
	if protocol in (Protocol.BOSCH_BCM, Protocol.ISO_9141) and any(parse_request(x, Framing.BCM) for x in requests):
		return Framing.BCM
	return None

def _is_frozen (node: CurrentDataNode) -> bool:
	"""Read with ReadFreezeFrameData: values from when a code was stored, not from now"""
	return node.request is not None and node.request.service == 0x12

def _duration (text: str) -> str:
	"""GDS mixes plain seconds, '2 Sec' and Korean ones. Empty if there is no limit"""
	match = re.fullmatch(r'(\d+)\s*(?:Sec|초)?', text)
	if match is None:
		return text
	return '' if match.group(1) == '0' else match.group(1) + ' s'

def _clean_unit (unit: str) -> str:
	return {"'C": '°C', "'F": '°F', "'": '°', '0': ''}.get(unit, unit)
