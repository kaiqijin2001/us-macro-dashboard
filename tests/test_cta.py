import sys, unittest, datetime as dt
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from fetch_cta import compute, positions, completed, pd, np

class TestCTA(unittest.TestCase):
    def setUp(self):
        self.c=pd.Series(np.linspace(100,200,600),index=pd.bdate_range(end="2026-12-30",periods=600))
        self.df=pd.DataFrame(dict(Close=self.c,High=self.c+1,Low=self.c-1))

    def test_levels(self):
        levels=compute(self.df)["levels"]
        self.assertEqual(levels[0]["price"],round(self.c.iloc[-20],2))
        self.assertEqual(levels[1]["price"],round(self.c.iloc[-19:].mean(),2))
        for entry,(a,b) in zip(levels[8:11],[(10,40),(20,80),(50,200)]):
            for delta in [-1,1]:
                arr=np.r_[self.c.values,entry["price"]+delta]
                self.assertEqual(np.sign(arr[-a:].mean()-arr[-b:].mean()),delta)

    def test_session(self):
        for hour,expected in [(20,599),(21,600)]:
            self.assertEqual(len(completed(self.df,dt.datetime(2026,12,30,hour,tzinfo=dt.timezone.utc))),expected)

    def test_scenario(self):
        self.df['Close']=100+np.sin(np.arange(600))*5
        model=compute(self.df)
        for row in model['scenarios']:
            close=self.df.Close
            future=pd.Series(np.r_[close.values,close.iloc[-1]*(1+row['move']/100)])
            expected=positions(future)[0].iloc[-1]-positions(close)[0].iloc[-1]
            self.assertAlmostEqual(expected,row['delta'][0],places=2)
        self.assertLessEqual(abs(model["position"]),100)
