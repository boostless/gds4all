import argparse
import sys
from utils import load_texts
from data_types import Module
from connection import OPENPORT, DiagnosticError, EcuConnection
from selection import select_ecu_element, set_prefilled_selects
from dtc import decode_kwp_dtc_status, resolve_dtc_descriptions

def load_arguments():
    parser = argparse.ArgumentParser(description='Scan DTCs from a Hyundai ECU')
    parser.add_argument('-i', '--interactive-select', nargs='*', help='Prefill selections with indices', type=int, metavar='N')
    parser.add_argument('-k', '--kia', help='Use KIA vehicles', action='store_true')
    parser.add_argument('--interface', default=OPENPORT, help='gkbus port of the adapter, e.g. j2534:openport, can0, COM3 (default: %(default)s)')
    return parser.parse_args()


def main():
    args = load_arguments()
    if args.interactive_select:
       set_prefilled_selects(args.interactive_select)

    print('Loading definitions...')
    load_texts()

    ecu_element = select_ecu_element(args.kia)
    if ecu_element is None:
        print('[!] Failed to load ECU definition')
        return

    module = Module.from_xml(ecu_element)

    print(f'\nConnecting to {module.system_id}...')
    connection = EcuConnection(module, interface=args.interface)
    try:
        connection.connect()
        print('Reading DTCs...')
        dtcs = connection.read_dtcs()
        dtcs_with_descriptions = resolve_dtc_descriptions(dtcs, module)
        print(f'\n{len(dtcs)} DTC(s) found:')
        for dtc in dtcs_with_descriptions:
            status_labels = decode_kwp_dtc_status(dtc.status) if dtc.status is not None else []
            status_str = ', '.join(status_labels) or 'Unknown'
            print(f'  {dtc.header}: {dtc.description or "(unknown code)"} ({status_str})')
        if dtcs:
            print('\nClear DTCs? [y/n]')
            if input().strip().lower() == 'y':
                try:
                    connection.clear_dtcs()
                    print('DTCs cleared')
                except DiagnosticError as e:
                    print('Error: {}'.format(e))
        else:
            print('No DTCs detected')
    except DiagnosticError as e:
        print('[!] {}'.format(e))
    finally:
        connection.disconnect()

if __name__ == '__main__':
    sys.stdout.reconfigure(errors='replace') # some texts are Korean, not every console can show that
    main()
