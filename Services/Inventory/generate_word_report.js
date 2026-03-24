/**
 * Usage: node generate_word_report.js <report_id> <content_file>
 */

const fs = require('fs');
const { Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell,
        HeadingLevel, AlignmentType, BorderStyle, WidthType, ShadingType,
        LevelFormat } = require('docx');

// Page size configuration (US Letter)
const PAGE_CONFIG = {
    width: 12240,   // 8.5 inches
    height: 15840,  // 11 inches
    margin: { top: 1440, right: 1440, bottom: 1440, left: 1440 }  // 1 inch margins
};

// Color scheme
const COLORS = {
    primary: '667eea',
    secondary: '764ba2',
    headerBg: 'D5E8F0',
    borderGray: 'CCCCCC',
    textDark: '2c3e50'
};

/**
 * Parse Gemini response into structured sections
 */
function parseGeminiResponse(content) {
    const sections = [];
    const lines = content.split('\n');
    
    let currentSection = null;
    let currentParagraph = [];
    let inTable = false;
    let tableRows = [];
    
    for (let i = 0; i < lines.length; i++) {
        const line = lines[i].trim();
        
        // Skip empty lines
        if (!line) {
            if (currentParagraph.length > 0) {
                if (currentSection) {
                    currentSection.paragraphs.push(currentParagraph.join(' '));
                }
                currentParagraph = [];
            }
            continue;
        }
        
        // Check for headings
        if (line.startsWith('#')) {
            // Save previous section
            if (currentSection) {
                if (currentParagraph.length > 0) {
                    currentSection.paragraphs.push(currentParagraph.join(' '));
                    currentParagraph = [];
                }
                sections.push(currentSection);
            }
            
            // Create new section
            const level = line.match(/^#+/)[0].length;
            const title = line.replace(/^#+\s*/, '');
            
            currentSection = {
                type: 'heading',
                level: level,
                title: title,
                paragraphs: [],
                tables: []
            };
        }
        // Check for table rows (markdown style: | col1 | col2 |)
        else if (line.includes('|')) {
            if (!inTable) {
                inTable = true;
                tableRows = [];
            }
            
            const cells = line.split('|')
                .map(cell => cell.trim())
                .filter(cell => cell.length > 0);
            
            // Skip separator rows (|---|---|)
            if (!cells.every(cell => cell.match(/^-+$/))) {
                tableRows.push(cells);
            }
        }
        // End of table
        else if (inTable) {
            inTable = false;
            if (tableRows.length > 0 && currentSection) {
                currentSection.tables.push(tableRows);
                tableRows = [];
            }
            currentParagraph.push(line);
        }
        // Regular text
        else {
            // Check for bullet points
            if (line.startsWith('*') || line.startsWith('-') || line.startsWith('•')) {
                if (currentParagraph.length > 0) {
                    if (currentSection) {
                        currentSection.paragraphs.push(currentParagraph.join(' '));
                    }
                    currentParagraph = [];
                }
                
                if (currentSection) {
                    if (!currentSection.bullets) {
                        currentSection.bullets = [];
                    }
                    currentSection.bullets.push(line.replace(/^[*\-•]\s*/, ''));
                }
            } else {
                currentParagraph.push(line);
            }
        }
    }
    
    // Save last section
    if (currentSection) {
        if (currentParagraph.length > 0) {
            currentSection.paragraphs.push(currentParagraph.join(' '));
        }
        if (inTable && tableRows.length > 0) {
            currentSection.tables.push(tableRows);
        }
        sections.push(currentSection);
    }
    
    return sections;
}

/**
 * Create a formatted table
 */
function createTable(rows) {
    const border = { style: BorderStyle.SINGLE, size: 1, color: COLORS.borderGray };
    const borders = { top: border, bottom: border, left: border, right: border };
    
    // Calculate column widths (equal distribution)
    const numColumns = rows[0].length;
    const contentWidth = 9360; // US Letter content width with 1" margins
    const columnWidth = Math.floor(contentWidth / numColumns);
    const columnWidths = Array(numColumns).fill(columnWidth);
    
    const tableRows = rows.map((row, rowIndex) => {
        const isHeader = rowIndex === 0;
        
        return new TableRow({
            children: row.map((cellText, colIndex) => {
                return new TableCell({
                    borders,
                    width: { size: columnWidths[colIndex], type: WidthType.DXA },
                    shading: isHeader ? 
                        { fill: COLORS.headerBg, type: ShadingType.CLEAR } : 
                        { fill: 'FFFFFF', type: ShadingType.CLEAR },
                    margins: { top: 80, bottom: 80, left: 120, right: 120 },
                    children: [
                        new Paragraph({
                            children: [
                                new TextRun({
                                    text: cellText,
                                    bold: isHeader,
                                    size: isHeader ? 22 : 20
                                })
                            ]
                        })
                    ]
                });
            })
        });
    });
    
    return new Table({
        width: { size: 100, type: WidthType.PERCENTAGE },
        columnWidths: columnWidths,
        rows: tableRows
    });
}

/**
 * Create document from parsed sections
 */
function createDocument(sections) {
    const children = [];
    
    // Add title page
    children.push(
        new Paragraph({
            children: [
                new TextRun({
                    text: 'Veterinary Laboratory',
                    size: 36,
                    bold: true,
                    color: COLORS.primary
                })
            ],
            alignment: AlignmentType.CENTER,
            spacing: { after: 120 }
        }),
        new Paragraph({
            children: [
                new TextRun({
                    text: 'Inventory Management Report',
                    size: 32,
                    bold: true,
                    color: COLORS.textDark
                })
            ],
            alignment: AlignmentType.CENTER,
            spacing: { after: 400 }
        }),
        new Paragraph({
            children: [
                new TextRun({
                    text: `Generated on ${new Date().toLocaleDateString('en-US', {
                        year: 'numeric',
                        month: 'long',
                        day: 'numeric',
                        hour: '2-digit',
                        minute: '2-digit'
                    })}`,
                    size: 22,
                    italics: true
                })
            ],
            alignment: AlignmentType.CENTER,
            spacing: { after: 400 }
        })
    );
    
    // Add a page break
    children.push(
        new Paragraph({
            children: [],
            pageBreakBefore: true
        })
    );
    
    // Process sections
    sections.forEach(section => {
        // Add heading
        const headingLevel = Math.min(section.level, 3);
        children.push(
            new Paragraph({
                heading: [HeadingLevel.HEADING_1, HeadingLevel.HEADING_2, HeadingLevel.HEADING_3][headingLevel - 1],
                children: [
                    new TextRun({
                        text: section.title,
                        bold: true
                    })
                ],
                spacing: { before: 240, after: 180 }
            })
        );
        
        // Add paragraphs
        section.paragraphs.forEach(para => {
            children.push(
                new Paragraph({
                    children: [new TextRun({ text: para, size: 24 })],
                    spacing: { after: 120 }
                })
            );
        });
        
        // Add bullet lists
        if (section.bullets) {
            section.bullets.forEach(bullet => {
                children.push(
                    new Paragraph({
                        numbering: { reference: 'bullets', level: 0 },
                        children: [new TextRun({ text: bullet, size: 24 })],
                        spacing: { after: 80 }
                    })
                );
            });
        }
        
        // Add tables
        if (section.tables) {
            section.tables.forEach(tableData => {
                children.push(createTable(tableData));
                children.push(new Paragraph({ children: [], spacing: { after: 200 } }));
            });
        }
    });
    
    // Create document
    const doc = new Document({
        styles: {
            default: {
                document: {
                    run: { font: 'Arial', size: 24 }
                }
            },
            paragraphStyles: [
                {
                    id: 'Heading1',
                    name: 'Heading 1',
                    basedOn: 'Normal',
                    next: 'Normal',
                    quickFormat: true,
                    run: { size: 32, bold: true, font: 'Arial', color: COLORS.primary },
                    paragraph: { spacing: { before: 240, after: 180 }, outlineLevel: 0 }
                },
                {
                    id: 'Heading2',
                    name: 'Heading 2',
                    basedOn: 'Normal',
                    next: 'Normal',
                    quickFormat: true,
                    run: { size: 28, bold: true, font: 'Arial', color: COLORS.textDark },
                    paragraph: { spacing: { before: 180, after: 120 }, outlineLevel: 1 }
                },
                {
                    id: 'Heading3',
                    name: 'Heading 3',
                    basedOn: 'Normal',
                    next: 'Normal',
                    quickFormat: true,
                    run: { size: 26, bold: true, font: 'Arial' },
                    paragraph: { spacing: { before: 160, after: 100 }, outlineLevel: 2 }
                }
            ]
        },
        numbering: {
            config: [
                {
                    reference: 'bullets',
                    levels: [
                        {
                            level: 0,
                            format: LevelFormat.BULLET,
                            text: '•',
                            alignment: AlignmentType.LEFT,
                            style: {
                                paragraph: {
                                    indent: { left: 720, hanging: 360 }
                                }
                            }
                        }
                    ]
                }
            ]
        },
        sections: [{
            properties: {
                page: {
                    size: {
                        width: PAGE_CONFIG.width,
                        height: PAGE_CONFIG.height
                    },
                    margin: PAGE_CONFIG.margin
                }
            },
            children: children
        }]
    });
    
    return doc;
}

/**
 * Main execution
 */
async function main() {
    try {
        const args = process.argv.slice(2);
        
        if (args.length < 2) {
            console.error('Usage: node generate_word_report.js <report_id> <content_file>');
            process.exit(1);
        }
        
        const reportId = args[0];
        const contentFile = args[1];
        
        // Read content
        const content = fs.readFileSync(contentFile, 'utf8');
        
        // Parse content
        const sections = parseGeminiResponse(content);
        
        // Create document
        const doc = createDocument(sections);
        
        // Generate buffer
        const buffer = await Packer.toBuffer(doc);
        
        // Save file
        const outputPath = `/tmp/report_${reportId}_${Date.now()}.docx`;
        fs.writeFileSync(outputPath, buffer);
        
        console.log(outputPath);
        
    } catch (error) {
        console.error('Error generating document:', error);
        process.exit(1);
    }
}

// Run if called directly
if (require.main === module) {
    main();
}

module.exports = { createDocument, parseGeminiResponse };