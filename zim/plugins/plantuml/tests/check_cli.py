"""Exercise representative diagram families using Debian's actual PlantUML CLI."""

import os
import subprocess

from renderer import ARGS, input_bytes, render_result


DIAGRAMS = {
    'sequence': ('uml', 'Alice -> Bob: Hello'),
    'class': ('uml', 'class User\nclass Account\nUser --> Account'),
    'activity': ('uml', 'start\n:Review;\nstop'),
    'component': ('uml', '[Frontend] --> [Backend]'),
    'deployment': ('uml', 'node Server\nartifact App\nServer -- App'),
    'use case': ('uml', 'actor User\nusecase Checkout\nUser --> Checkout'),
    'state': ('uml', '[*] --> Ready\nReady --> [*]'),
    'object': ('uml', 'object alice\nobject bob\nalice -- bob'),
    'timing': ('uml', 'robust "Signal" as S\n@0\nS is Low\n@10\nS is High'),
    'mind map': ('mindmap', '* Root\n** Branch'),
    'work breakdown': ('wbs', '* Product\n** Design'),
    'Gantt': ('gantt', '[Task] lasts 3 days'),
    'Salt': ('salt', '{\n[OK]\n}'),
    'Ditaa': ('ditaa', '+-----+\n| Box |\n+-----+'),
    'Archimate': ('uml', 'archimate #Application "Billing" as Billing\n'
                        'archimate #Technology "Server" as Server\nBilling --> Server'),
    'information engineering': ('uml', 'entity Customer\nentity Order\nCustomer ||--o{ Order'),
    'network': ('uml', 'nwdiag {\nnetwork dmz {\nweb01 [address = "210.x.x.1"];\n}\n}'),
    'math': ('math', 'x^2 + y^2 = z^2'),
    'LaTeX': ('latex', r'\frac{a}{b}'),
}


if __name__ == '__main__':
    environment = dict(os.environ)
    environment.pop('DISPLAY', None)
    for name, (tag, body) in DIAGRAMS.items():
        source = f'@start{tag}\n{body}\n@end{tag}\n'
        result = subprocess.run(['plantuml', *ARGS], input=input_bytes(source),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=15, env=environment)
        try:
            render_result(result.returncode, result.stdout, result.stderr)
        except ValueError as error:
            raise SystemExit(f'{name}: {error}') from error
        print(f'{name}: PNG OK')
