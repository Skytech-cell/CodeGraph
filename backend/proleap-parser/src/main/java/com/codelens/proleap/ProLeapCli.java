package com.codelens.proleap;

import java.io.File;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import io.proleap.cobol.asg.metamodel.ASGElement;
import io.proleap.cobol.asg.metamodel.CompilationUnit;
import io.proleap.cobol.asg.metamodel.Program;
import io.proleap.cobol.asg.metamodel.ProgramUnit;
import io.proleap.cobol.asg.metamodel.call.ProcedureCall;
import io.proleap.cobol.asg.metamodel.data.DataDivision;
import io.proleap.cobol.asg.metamodel.data.datadescription.DataDescriptionEntry;
import io.proleap.cobol.asg.metamodel.data.datadescription.DataDescriptionEntryContainer;
import io.proleap.cobol.asg.metamodel.data.file.FileDescriptionEntry;
import io.proleap.cobol.asg.metamodel.data.file.FileSection;
import io.proleap.cobol.asg.metamodel.data.linkage.LinkageSection;
import io.proleap.cobol.asg.metamodel.data.localstorage.LocalStorageSection;
import io.proleap.cobol.asg.metamodel.data.workingstorage.WorkingStorageSection;
import io.proleap.cobol.asg.metamodel.procedure.Paragraph;
import io.proleap.cobol.asg.metamodel.procedure.ProcedureDivision;
import io.proleap.cobol.asg.metamodel.procedure.Section;
import io.proleap.cobol.asg.params.CobolParserParams;
import io.proleap.cobol.asg.params.impl.CobolParserParamsImpl;
import io.proleap.cobol.asg.runner.impl.CobolParserRunnerImpl;
import io.proleap.cobol.preprocessor.CobolPreprocessor.CobolSourceFormatEnum;

public class ProLeapCli {

    private static String quote(String value) {
        if (value == null) return "null";
        String escaped = value
            .replace("\\", "\\\\")
            .replace("\"", "\\\"")
            .replace("\r", "\\r")
            .replace("\n", "\\n")
            .replace("\t", "\\t");
        return "\"" + escaped + "\"";
    }

    private static int lineOf(ASGElement element) {
        if (element == null || element.getCtx() == null || element.getCtx().getStart() == null) {
            return 1;
        }
        return element.getCtx().getStart().getLine();
    }

    private static Paragraph findEnclosingParagraph(ASGElement element) {
        ASGElement current = element != null ? element.getParent() : null;
        while (current != null) {
            if (current instanceof Paragraph) {
                return (Paragraph) current;
            }
            current = current.getParent();
        }
        return null;
    }

    private static void collectEntries(
            DataDescriptionEntryContainer container,
            List<DataDescriptionEntry> out) {
        if (container == null || container.getDataDescriptionEntries() == null) {
            return;
        }
        for (DataDescriptionEntry entry : container.getDataDescriptionEntries()) {
            collectEntries(entry, out);
        }
    }

    private static void collectEntries(DataDescriptionEntry entry, List<DataDescriptionEntry> out) {
        if (entry == null) {
            return;
        }

        out.add(entry);
        if (entry instanceof DataDescriptionEntryContainer) {
            collectEntries((DataDescriptionEntryContainer) entry, out);
        }
    }

    private static int extractLevel(DataDescriptionEntry entry) {
        try {
            Method m = entry.getClass().getMethod("getLevelNumber");
            Object val = m.invoke(entry);
            if (val instanceof Integer) {
                return (Integer) val;
            }
        } catch (ReflectiveOperationException ignored) {
        }
        return 0;
    }

    private static String extractPicture(DataDescriptionEntry entry) {
        try {
            Method pictureClauseMethod = entry.getClass().getMethod("getPictureClause");
            Object pictureClause = pictureClauseMethod.invoke(entry);
            if (pictureClause != null) {
                Method pictureStringMethod = pictureClause.getClass().getMethod("getPictureString");
                Object pictureString = pictureStringMethod.invoke(pictureClause);
                if (pictureString instanceof String) {
                    return (String) pictureString;
                }
            }
        } catch (ReflectiveOperationException ignored) {
        }
        return null;
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 1) {
            System.err.println("Usage: ProLeapCli <cobol-file> [FIXED|TANDEM|VARIABLE]");
            System.exit(1);
        }

        File inputFile = new File(args[0]).getAbsoluteFile();
        if (!inputFile.isFile()) {
            throw new IllegalArgumentException("COBOL file not found: " + inputFile);
        }

        CobolSourceFormatEnum format = args.length > 1
            ? CobolSourceFormatEnum.valueOf(args[1].toUpperCase())
            : CobolSourceFormatEnum.FIXED;

        CobolParserParams params = new CobolParserParamsImpl();
        params.setFormat(format);
        File parentDir = inputFile.getParentFile();
        if (parentDir != null && parentDir.isDirectory()) {
            params.setCopyBookDirectories(Collections.singletonList(parentDir));
        }

        Program program = new CobolParserRunnerImpl().analyzeFile(inputFile, params);

        StringBuilder json = new StringBuilder();
        json.append("{");
        json.append("\"status\":\"success\",");
        json.append("\"file\":").append(quote(inputFile.getName())).append(",");
        json.append("\"sourceFormat\":").append(quote(format.name())).append(",");
        json.append("\"compilationUnits\":[");

        List<CompilationUnit> units = program.getCompilationUnits();
        for (int u = 0; u < units.size(); u++) {
            if (u > 0) json.append(",");
            CompilationUnit unit = units.get(u);

            json.append("{");
            json.append("\"name\":").append(quote(unit.getName())).append(",");
            json.append("\"programs\":[");

            List<ProgramUnit> programUnits = unit.getProgramUnits();
            for (int p = 0; p < programUnits.size(); p++) {
                if (p > 0) json.append(",");
                ProgramUnit programUnit = programUnits.get(p);

                json.append("{");
                json.append("\"variables\":[");

                List<DataDescriptionEntry> entries = new ArrayList<>();
                DataDivision dataDivision = programUnit.getDataDivision();
                if (dataDivision != null) {
                    FileSection fileSection = dataDivision.getFileSection();
                    if (fileSection != null && fileSection.getFileDescriptionEntries() != null) {
                        for (FileDescriptionEntry fde : fileSection.getFileDescriptionEntries()) {
                            collectEntries(fde, entries);
                        }
                    }
                    WorkingStorageSection ws = dataDivision.getWorkingStorageSection();
                    if (ws != null) {
                        collectEntries(ws, entries);
                    }
                    LocalStorageSection ls = dataDivision.getLocalStorageSection();
                    if (ls != null) {
                        collectEntries(ls, entries);
                    }
                    LinkageSection linkage = dataDivision.getLinkageSection();
                    if (linkage != null) {
                        collectEntries(linkage, entries);
                    }
                }

                for (int v = 0; v < entries.size(); v++) {
                    if (v > 0) json.append(",");
                    DataDescriptionEntry entry = entries.get(v);

                    json.append("{");
                    json.append("\"name\":").append(quote(entry.getName())).append(",");
                    json.append("\"level\":").append(extractLevel(entry)).append(",");
                    json.append("\"type\":").append(quote(extractPicture(entry))).append(",");
                    json.append("\"line\":").append(lineOf(entry));
                    json.append("}");
                }

                json.append("],");
                json.append("\"paragraphs\":[");

                ProcedureDivision procedure = programUnit.getProcedureDivision();
                if (procedure != null) {
                    List<Paragraph> allParagraphs = new ArrayList<>();
                    if (procedure.getParagraphs() != null) {
                        allParagraphs.addAll(procedure.getParagraphs());
                    }
                    if (procedure.getSections() != null) {
                        for (Section section : procedure.getSections()) {
                            if (section.getParagraphs() != null) {
                                allParagraphs.addAll(section.getParagraphs());
                            }
                        }
                    }

                    // ProLeap attaches ProcedureCall objects to the TARGET paragraph (incoming edges).
                    // Invert them via getParent() traversal so each paragraph lists its OUTGOING calls.
                    Map<Paragraph, List<String>> outgoingCalls = new LinkedHashMap<>();
                    for (Paragraph para : allParagraphs) {
                        outgoingCalls.put(para, new ArrayList<>());
                    }

                    for (Paragraph target : allParagraphs) {
                        if (target.getCalls() == null) continue;
                        for (ProcedureCall call : target.getCalls()) {
                            Paragraph caller = findEnclosingParagraph(call);
                            if (caller != null && outgoingCalls.containsKey(caller)) {
                                outgoingCalls.get(caller).add(target.getName());
                            }
                        }
                    }

                    for (int q = 0; q < allParagraphs.size(); q++) {
                        if (q > 0) json.append(",");
                        Paragraph paragraph = allParagraphs.get(q);
                        List<String> calls = outgoingCalls.getOrDefault(paragraph, Collections.emptyList());

                        json.append("{");
                        json.append("\"name\":").append(quote(paragraph.getName())).append(",");
                        json.append("\"line\":").append(lineOf(paragraph)).append(",");
                        json.append("\"calls\":[");

                        for (int c = 0; c < calls.size(); c++) {
                            if (c > 0) json.append(",");
                            json.append(quote(calls.get(c)));
                        }

                        json.append("]}");
                    }
                }

                json.append("]}");
            }

            json.append("]}");
        }

        json.append("]}");
        System.out.println(json.toString());
    }
}