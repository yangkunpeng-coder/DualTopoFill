"""Dataset dispatch. GIS dependencies are loaded only when TIGER is selected."""
from .polytopobench import PolyTopoBenchAdapter


def create_adapter(name, settings):
    if name == 'polytopobench':
        return PolyTopoBenchAdapter(settings['root'])
    if name == 'tiger':
        from .tiger import TigerAdapter
        return TigerAdapter(settings)
    raise ValueError(f'Unknown dataset adapter: {name}')
