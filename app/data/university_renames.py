"""Directory domains that universities have left, mapped to their record in the official register.

The open university directory still lists names and domains from the 2000s ("Academy of Economics in Cracow",
ae.krakow.pl). Without this list the register would add the same university a second time. The value is the
domain in the register, or the official name when the register has no website for it. Universities that were
merged into another one are left out on purpose: they are not the same institution.
"""

RENAMED: dict[str, dict[str, str]] = {
    "Poland": {
        "ae.katowice.pl": "ue.katowice.pl", "ae.krakow.pl": "uek.krakow.pl", "ae.poznan.pl": "ue.poznan.pl", "ae.wroc.pl": "uew.pl",
        "amb.edu.pl": "umb.edu.pl", "amg.gda.pl": "gumed.edu.pl", "am.lodz.pl": "umed.pl", "am.lublin.pl": "umlub.edu.pl",
        "amwaw.edu.pl": "wum.edu.pl", "am.wroc.pl": "umw.edu.pl", "usoms.poznan.pl": "ump.edu.pl", "pam.szczecin.pl": "pum.edu.pl",
        "slam.katowice.pl": "sum.edu.pl", "ap.siedlce.pl": "uws.edu.pl", "ar.krakow.pl": "urk.edu.pl", "ar.lublin.pl": "up.edu.pl",
        "ar.wroc.pl": "upwr.edu.pl", "au.poznan.pl": "puls.edu.pl", "sggw.waw.pl": "sggw.edu.pl", "aspkat.edu.pl": "asp.katowice.pl",
        "asp.poznan.pl": "uap.edu.pl", "collegium.edu.pl": "civitas.edu.pl", "dswe.wroc.pl": "ideis.pl", "filmowka.lodz.pl": "filmschool.lodz.pl",
        "ksw.edu.pl": "uafm.edu.pl", "man.radom.pl": "uniwersytetradom.pl", "pb.bialystok.pl": "pb.edu.pl", "pg.gda.pl": "pg.edu.pl",
        "pjwstk.edu.pl": "pja.edu.pl", "pol.lublin.pl": "pollub.pl", "pu.kielce.pl": "ujk.edu.pl", "pwst.krakow.pl": "ast.krakow.pl",
        "pwsz.eu": "answalcz.pl", "pwsz.pila.pl": "ans.pila.pl", "pz.zgora.pl": "uz.zgora.pl", "ub.edu.pl": "uwb.edu.pl",
        "uni.torun.pl": "umk.pl", "univ.gda.pl": "ug.edu.pl", "univ.rzeszow.pl": "ur.edu.pl", "univ.szczecin.pl": "usz.edu.pl",
        "uni.wroc.pl": "uwr.edu.pl", "utp.edu.pl": "pbs.edu.pl", "wship.edu.pl": "lazarski.pl", "wsisiz.edu.pl": "wit.edu.pl",
        "wsm.gdynia.pl": "umg.edu.pl", "wsm.szczecin.pl": "pm.szczecin.pl", "wsp.bydgoszcz.pl": "ukw.edu.pl", "wsp.czest.pl": "ujd.edu.pl",
        "wspiz.edu.pl": "kozminski.edu.pl", "wsp.krakow.pl": "uken.krakow.pl", "wsp.slupsk.pl": "upsl.edu.pl", "wsps.waw.pl": "aps.edu.pl",
        "wsb.poznan.pl": "Uniwersytet WSB Merito w Poznaniu",
        "wat.edu.pl": "Wojskowa Akademia Techniczna im. Jarosława Dąbrowskiego",
    },
    "Ukraine": {
        "arosmu.org": "onmedu.edu.ua", "chnu.cv.ua": "chnu.edu.ua", "donmeduni.com": "dnmu.edu.ua", "duep.edu": "duan.edu.ua",
        "kma.mk.ua": "chdu.edu.ua", "kse.org.ua": "university.kse.ua", "ksmu.kharkov.ua": "knmu.edu.ua", "lgpu.lg.ua": "luguniv.edu.ua",
        "ma.odessa.ua": "onma.edu.ua", "nauu.kiev.ua": "nubip.edu.ua", "ogasa.odessa.ua": "odaba.edu.ua", "osaft.odessa.ua": "ontu.edu.ua",
        "osmu.odessa.ua": "onmu.org.ua", "pntu.edu.ua": "nupp.edu.ua", "pu.if.ua": "cnu.edu.ua", "pusku.edu.ua": "puet.edu.ua",
        "tane.edu.ua": "wunu.edu.ua", "tu.edu.te.ua": "tntu.edu.ua", "tup.km.ua": "khmnu.edu.ua", "uamsa.net": "pdmu.edu.ua",
        "ukma.kiev.ua": "ukma.edu.ua", "ukrfa.kharkov.ua": "nuph.edu.ua", "uosa.uar.net": "oa.edu.ua", "usmtu.edu.ua": "nuos.edu.ua",
        "vdu.edu.ua": "vnu.edu.ua", "vnmu.vn.ua": "vnmu.edu.ua", "vstu.vinnica.ua": "vntu.edu.ua", "zntu.edu.ua": "zp.edu.ua",
        "npu.edu.ua": 'Український державний університет імені Михайла Драгоманова',
        "univ.uzhgorod.ua": 'Ужгородський університет',
    },
}
