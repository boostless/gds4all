import os
import xml.etree.ElementTree as ET

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFINITIONS_DIR = os.path.join(BASE_DIR, 'decrypted_xef')

messages = {}
collections = {}
_lookup_tables = {}

def _get (xml, param: str, default = None, cast_to = None, cast_args: tuple = ()):
	value = xml.get(param, default)

	if value == '':
		return default

	if cast_to and value is not None:
		try:
			value = cast_to(value, *cast_args)
		except (TypeError, ValueError):
			value = default

	return value

def get_lookup_table (identifier: str) -> list | None:
	if identifier in _lookup_tables:
		return _lookup_tables[identifier]
	for extension in ('lut', 'LUT'): # consistency [cool]
		try:
			with open(os.path.join(BASE_DIR, 'Lut', '{}.{}'.format(identifier, extension)), encoding='utf-8', errors='replace') as f:
				values = [line.strip() for line in f]
		except OSError:
			continue
		_lookup_tables[identifier] = values
		return values
	return None

def get_message (key: str, attribute: str = None):
	return messages.get(attribute, {}).get(key, '')

def get_from_collection (key: str, collection_name: str = 'currentdata'):
	return collections.get(collection_name, {}).get(key, '')

def definition_path (filename: str) -> str:
	return os.path.join(DEFINITIONS_DIR, filename)

def load_messages (dataset: str):
	tree = ET.parse(os.path.join(BASE_DIR, dataset)).getroot()
	for keyvalue in tree:
		messages.setdefault(keyvalue.attrib['attr'], {})[keyvalue.attrib['key']] = keyvalue.attrib['desc']

def load_collections (dataset: str):
	tree = ET.parse(os.path.join(BASE_DIR, dataset)).getroot()

	for collection in tree:
		collections[collection.tag] = {}
		for keyvalue in collection:
			collections[collection.tag][keyvalue.attrib['key']] = keyvalue.attrib['desc']

def load_texts ():
	"""Load every description table the definitions refer to. Does nothing the second time"""
	if messages and collections:
		return
	load_messages('decrypted_xef/add-ENG.xml')
	load_messages('decrypted_xef/keyvalue.xml')
	load_messages('decrypted_xef/keyvalueUnit.xml')
	load_collections('decrypted_xef/dtc-ENG.xml')
