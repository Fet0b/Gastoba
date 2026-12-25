import ipaddress

# Uma conexão IPv6 comum recebe um bloco /64 inteiro: os endereços dele são uma só origem.
_PREFIXO_IPV6 = 64


def normalizar_origem(origem: str) -> str:
    """A origem de uma tentativa de entrar, como o limite a conta.

    IPv6 vira a rede /64; IPv4 mapeado em IPv6 é o próprio IPv4; o que não é IP fica como está.
    """
    try:
        endereco = ipaddress.ip_address(origem)
    except ValueError:
        return origem
    if isinstance(endereco, ipaddress.IPv4Address):
        return str(endereco)
    if endereco.ipv4_mapped is not None:
        return str(endereco.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(endereco), _PREFIXO_IPV6), strict=False))
