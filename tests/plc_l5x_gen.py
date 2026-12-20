"""Small Logix exports written for Rungstone's tests: l5x() returns the text of an .L5X with the given parts."""

HEAD = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<RSLogix5000Content SchemaRevision="1.0" SoftwareRevision="33.01" TargetName="Cell" TargetType="Controller" '
        'ContainsContext="false" ExportDate="%s" ExportOptions="NoRawData L5KData DecoratedData">\n'
        '<Controller Use="Target" Name="Cell" ProcessorType="1769-L33ER" MajorRev="33" MinorRev="11"%s>\n')


def dint(name, value, extra=""):
    return ('<Tag Name="%s" TagType="Base" DataType="DINT" Radix="Decimal"%s><Data Format="Decorated">'
            '<DataValue DataType="DINT" Radix="Decimal" Value="%s"/></Data></Tag>' % (name, extra, value))


def string(name, text, length=None):
    return ('<Tag Name="%s" TagType="Base" DataType="STRING"><Data Format="Decorated"><Structure DataType="STRING">'
            '<DataValueMember Name="LEN" DataType="DINT" Radix="Decimal" Value="%d"/><DataValueMember Name="DATA" '
            'DataType="STRING" Radix="ASCII"><![CDATA[\'%s\']]></DataValueMember></Structure></Data></Tag>'
            % (name, len(text) if length is None else length, text))


def struct(name, dtype, members, dims=None):
    """members: [(member, data type, value)]; dims: element count of an array of the structure."""
    def one(vals):
        return "".join('<DataValueMember Name="%s" DataType="%s" Radix="Decimal" Value="%s"/>' % m for m in vals)
    if dims is None:
        body = '<Structure DataType="%s">%s</Structure>' % (dtype, one(members))
    else:
        body = '<Array DataType="%s" Dimensions="%d">%s</Array>' % (dtype, dims, "".join(
            '<Element Index="[%d]"><Structure DataType="%s">%s</Structure></Element>' % (i, dtype, one(members[i]))
            for i in range(dims)))
    return '<Tag Name="%s" TagType="Base" DataType="%s"%s><Data Format="Decorated">%s</Data></Tag>' % (
        name, dtype, ' Dimensions="%d"' % dims if dims is not None else "", body)


def rll(name, rungs, program="Main", tags=""):
    return ('<Program Name="%s" MainRoutineName="%s"><Tags>%s</Tags><Routines><Routine Name="%s" Type="RLL">'
            '<RLLContent>%s</RLLContent></Routine></Routines></Program>' % (
                program, name, tags, name, "".join('<Rung Number="%d" Type="N"><Text><![CDATA[%s]]></Text></Rung>'
                                                    % (i, r) for i, r in enumerate(rungs))))


def l5x(tags="", programs="", aois="", modules="", datatypes="", extra="", export_date="Mon Dec 14 10:00:00 2026",
        controller_attrs=""):
    out = HEAD % (export_date, controller_attrs)
    if datatypes:
        out += "<DataTypes>%s</DataTypes>\n" % datatypes
    if modules:
        out += "<Modules>%s</Modules>\n" % modules
    if aois:
        out += "<AddOnInstructionDefinitions>%s</AddOnInstructionDefinitions>\n" % aois
    out += "<Tags>%s</Tags>\n<Programs>%s</Programs>\n" % (tags, programs)
    out += '<Tasks><Task Name="T" Type="CONTINUOUS" Priority="10"><ScheduledPrograms><ScheduledProgram Name="Main"/>' \
           '</ScheduledPrograms></Task></Tasks>\n%s</Controller>\n</RSLogix5000Content>\n' % extra
    return out
