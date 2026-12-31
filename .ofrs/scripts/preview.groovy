// Only run on trusted locally generated fixtures. Requires Oracle Desktop jlib.
import oracle.xdo.template.*
def dir = new File(args[0])
def path = { new File(dir, it).absolutePath }
if (args[1] == 'xls') {
    def x = new ExcelProcessor()
    x.setTemplate(path('layout.xls'))
    x.setData(path(args.length>2 ? args[2] : 'input.xml'))
    x.setOutput(path('preview.xls'))
    x.process()
} else {
    def r = new RTFProcessor(path('layout.rtf'))
    r.setOutput(path('preview.fo'))
    r.process()
    def f = new FOProcessor()
    f.setData(path(args.length>2 ? args[2] : 'input.xml'))
    f.setTemplate(path('preview.fo'))
    f.setOutput(path('preview.pdf'))
    f.setOutputFormat(FOProcessor.FORMAT_PDF)
    f.generate()
}