"""Sigles utiles au travail RH pénitentiaire ; aucune entrée ne crée une règle de droit."""

KNOWN_TERMS = {
    "DRHRS": "département des ressources humaines et des relations sociales",
    "DISP": "direction interrégionale des services pénitentiaires",
    "PS": "personnel de surveillance (dans le contexte RH pénitentiaire)",
    "CMO": "congé de maladie ordinaire",
    "CITIS": "congé pour invalidité temporaire imputable au service",
    "CITTIS": "variante orthographique fréquente de CITIS, à corriger sans en faire un régime distinct",
    "CLM": "congé de longue maladie",
    "CLD": "congé de longue durée",
    "ASA": "autorisation spéciale d'absence",
    "CGFP": "code général de la fonction publique",
    "FPE": "fonction publique de l'État",
    "FPT": "fonction publique territoriale",
    "FPH": "fonction publique hospitalière",
    "SPIP": "service pénitentiaire d'insertion et de probation",
    "CPIP": "conseiller pénitentiaire d'insertion et de probation",
    "CAP": "commission administrative paritaire",
    "CCP": "commission consultative paritaire",
    "CSA": "comité social d'administration",
    "ENAP": "École nationale d'administration pénitentiaire",
    "ERIS": "équipe régionale d'intervention et de sécurité",
    "ELSP": "équipe locale de sécurité pénitentiaire",
    "ETPT": "équivalent temps plein annuel travaillé",
}

# Nomenclature locale explicitement décrite par l'utilisateur DRHRS. Ces codes
# d'organisation du travail ne démontrent pas un statut statutaire ou un droit.
LOCAL_TERMS = {
    "DET": "détention : personnel de surveillance en service de détention avec travail de nuit",
    "PFNA": "poste fixe non administratif : surveillant en détention sans travail de nuit",
    "PFDA": (
        "poste fixe dit administratif : surveillant sur des fonctions de proximité "
        "telles que RH, économat ou régie des comptes nominatifs"
    ),
    "ADM": "code de statut des officiers pénitentiaires dans la nomenclature DRHRS",
}


def terminology_instruction() -> str:
    terms = " ; ".join(f"{key} = {value}" for key, value in KNOWN_TERMS.items())
    local = " ; ".join(f"{key} = {value}" for key, value in LOCAL_TERMS.items())
    return (
        "Glossaire de lecture RH pénitentiaire (terminologie, non fondement juridique) : "
        f"{terms}. Nomenclature locale DRHRS fournie par l'utilisateur : {local}. "
        "Ces codes décrivent l'organisation du travail et ne prouvent pas à eux seuls "
        "le grade, la qualité de titulaire ou le congé applicable. "
        "Si un autre sigle est inconnu ou peut désigner "
        "plusieurs choses selon le contexte, demandez ce qu'il signifie avant d'en tirer "
        "une conclusion. Développez le sigle la première fois qu'il est utile dans la réponse."
    )
