"""
@module: invisible characters

What prints as nothing, in one place: the profile name refuses it and the filter of offensive names
sees through it.
"""

# Letters and a symbol that print as blank and that no Unicode category tells from a real one: the
# Hangul and Khmer fillers and the braille blank (all dots off). The rest of the invisible
# characters is found by category (Cf, Mn, Zl, Zp, Cc, Cn).
FILLER_CODE_POINTS = (0x3164, 0xFFA0, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800)
